"""R1 item 5 + the public build (fix/public-build): the maintainer's own values live in a private env file, not in the code. Loading that file gives exactly what the code defaulted to
at commit 6cde50d (plus the keys that replaced the names the code still carried), the installer carries every variable in it into the launchd plist, and the shipped source names none of his machines.
This file is NEVER shipped (tests are held back from the bundle and the public export)."""
import json, os, re, subprocess, sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.environ.get("DIT_MAINTAINER_ENV") or __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/deploy/dit-maintainer.env"

pytestmark = pytest.mark.skipif(not os.path.isfile(ENV_FILE), reason="the maintainer env file is not on this machine")

HOME = os.path.expanduser("~")
# what the code returned at 6cde50d with no environment set (and, for the keys added later, what the code held as literals at eab99d3)
OLD = {
    "EXCLUDED_UUIDS": ["00000000-0000-0000-0000-000000000001"],
    "EXCLUDED_VOLUMES": ["STUDIO-SYS-01", "A001"],
    "DRIVE_COPY_VOLUME": "STUDIO-SYS-02",
    "SYSTEM_VOLUMES": ["STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-VAULT-A", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B", "STUDIO-VAULT-B", "ARCH05", "ARCH09"],
    "OFF_LIMITS_VOLUMES": ["a001"],
    "OTHER_SENTINELS": [".system-mount-sentinel", ".system-vault-id"],
    "NEVER_CARD_NAME_RE": r"^(STUDIO-.*|4TEX?\d+.*)$",
    "HOST_SUFFIXES": [".local", ".ts.net"],
    "CLOUD_FOLDER_NAMES": ["modellibrary"],
    "ALIASES": {"studio_sys_02.unlock": "drive_copy.unlock", "studio_sys_02.lock": "drive_copy.lock"},
    "SECRETS": os.path.join(HOME, ".private-config", "dit-telegram.env"),
    "REPL_TOKEN_FILE": os.path.join(HOME, ".private-config", "dit-repl.env"),
    "WHEELHOUSE": os.path.join(HOME, ".2t5-dit", "wheelhouse"),
    "assets_url": "https://mini.tailnet-example.ts.net:8450",
    "company": "2T5 Film",
    "fps": 25.0,
    "extra": [["ModelLibrary (GDrive)", os.path.expanduser("~/Library/CloudStorage/user@example.com/My Drive/ModelLibrary")]],
}


def _sourced_env():
    r = subprocess.run(["/bin/bash", "-c", 'set -a; . "$F"; set +a; env -0'], capture_output=True, text=True, env={"F": ENV_FILE, "HOME": HOME, "PATH": "/usr/bin:/bin"}, timeout=30)
    assert r.returncode == 0, r.stderr
    env = dict(kv.split("=", 1) for kv in r.stdout.split("\0") if "=" in kv)
    return {k: v for k, v in env.items() if k.startswith("DIT_")}


def _run_with(dit_env, code):
    r = subprocess.run([sys.executable, "-c", "import sys, json; sys.path.insert(0, %r)\n%s" % (ROOT, code)], capture_output=True, text=True, cwd=ROOT,
                       env={**dit_env, "HOME": HOME, "PATH": "/usr/bin:/bin"}, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_loading_the_env_file_gives_exactly_the_old_defaults():
    dit_env = _sourced_env()
    assert dit_env, "the file sets nothing"
    got = _run_with(dit_env,
                    "from dit import config, reports2, drive_detect, guard, decoders, door\n"
                    "print(json.dumps({'EXCLUDED_UUIDS': config.EXCLUDED_UUIDS, 'EXCLUDED_VOLUMES': config.EXCLUDED_VOLUMES, 'DRIVE_COPY_VOLUME': config.DRIVE_COPY_VOLUME,"
                    " 'SYSTEM_VOLUMES': config.SYSTEM_VOLUMES, 'OFF_LIMITS_VOLUMES': config.OFF_LIMITS_VOLUMES, 'OTHER_SENTINELS': config.OTHER_SENTINELS,"
                    " 'NEVER_CARD_NAME_RE': config.NEVER_CARD_NAME_RE, 'HOST_SUFFIXES': config.HOST_SUFFIXES, 'CLOUD_FOLDER_NAMES': config.CLOUD_FOLDER_NAMES,"
                    " 'SECRETS': config.SECRETS, 'REPL_TOKEN_FILE': config.REPL_TOKEN_FILE, 'WHEELHOUSE': config.WHEELHOUSE,"
                    " 'assets_url': config.DEFAULTS['assets_url'], 'legacy': config.LEGACY_ASSETS_URL,"
                    " 'company': reports2.HEADER_DEFAULT['company'], 'fps': config.flag_fps(), 'extra': drive_detect.DEFAULT_EXTRA_PATHS,"
                    " 'ALIASES': door.ALIASES, 'a001': guard.legacy_excluded_name('A001'), 'decoders0': decoders.decoder_dirs()[0]}))")
    for k, v in OLD.items():
        if k == "assets_url":
            assert got["assets_url"] == v and got["legacy"] == v
        else:
            assert got[k] == v, k
    assert got["a001"] is True
    assert got["decoders0"] == os.path.join(HOME, ".2t5-dit", "vendor", "decoders")


def test_the_same_protections_hold_with_the_env_loaded(tmp_path):
    """Behaviour, not just values: with the maintainer env the name rules, sentinels, host check, cloud-folder check and off-limits drive act as they did before the strip."""
    root = tmp_path / "v"
    (root / "plain").mkdir(parents=True)
    (root / "marked").mkdir()
    (root / "marked" / ".system-vault-id").write_text("x")
    got = _run_with(_sourced_env(),
                    "from dit import config, guard, choice, mediafacts, syncplus\n"
                    "R = %r\n"
                    "print(json.dumps({'arch1': guard.never_card_reason(R + '/plain', '2T5-STORE'), 'arch2': guard.never_card_reason(R + '/plain', '4TEX01 2'), 'arch3': guard.never_card_reason(R + '/plain', 'CARD_A'),"
                    " 'marker': guard.never_card_reason(R + '/marked', 'CARD_A'), 'sent': guard.system_sentinel(R + '/marked'), 'name_blocked': choice.name_blocked('2T5-X'),"
                    " 'host_ts': config.host_name_ok('mini.tailnet-example.ts.net'), 'host_other': config.host_name_ok('evil.example.com'), 'host_local': config.host_name_ok('box.local'),"
                    " 'gd': config.on_google_drive('/Users/x/Library/CloudStorage/GoogleDriveACCOUNT/My Drive/x'), 'plain_drive': config.on_google_drive('/Volumes/CARD_A/x'),"
                    " 'comfy': mediafacts.probe('/Volumes/Z/ModelLibrary (GDrive)/a.mov'), 'off': syncplus.off_limits('/Volumes/A001/x'), 'sys': guard.system_volume_name('STUDIO-ARCHIVE-A'),"
                    " 'exc': guard.legacy_excluded_name('STUDIO-SYS-01 1'), 'dc': guard.is_drive_copy('STUDIO-SYS-02 1')}))" % str(root))
    assert got["arch1"] == "named drive 2T5-STORE" and got["arch2"].startswith("named drive 4TEX01") and got["arch3"] is None
    assert got["marker"] == "carries the marker .system-vault-id" and got["sent"] == ".system-vault-id" and got["name_blocked"] == "named drive 2T5-X"
    assert got["host_ts"] is True and got["host_other"] is False and got["host_local"] is False
    assert got["gd"] is True and got["plain_drive"] is False
    assert "Google Drive path" in got["comfy"]["error"]
    assert got["off"] == "A001" and got["sys"] is True and got["exc"] is True and got["dc"] is True


def test_every_variable_of_the_file_is_one_the_installer_carries_into_the_plist():
    sys.path.insert(0, os.path.join(ROOT, "bin"))
    import install_env
    sh = open(os.path.join(ROOT, "bin", "install.sh")).read()
    # the installer carries the listed keys AND, since 2026-11-09, every other DIT_ key it finds in the maintainer file (install_env.maintainer_keys: a new key needs no list entry)
    missing = set(_sourced_env()) - set(install_env.SHELL_KEYS) - set(install_env.maintainer_keys(ENV_FILE))
    assert not missing, sorted(missing)
    assert 'dit-maintainer.env' in sh and 'set -a' in sh                       # the file is sourced with export on


def test_the_source_no_longer_names_his_machines():
    for rel in ("dit/config.py", "dit/drive_detect.py"):
        txt = open(os.path.join(ROOT, rel)).read()
        assert "tailnet-example" not in txt and "The maintaineremre" not in txt and "studio-mac" not in txt, rel
