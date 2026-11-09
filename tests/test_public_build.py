"""fix/public-build: what a stranger's install is (empty name rules, still safe), and that the shipped paths of the tree carry none of the studio's names.
Never shipped itself. The maintainer-env equivalence (same protections when his launch file is loaded) is in test_r1_maintainer_env.py."""
import json, os, re, subprocess, sys, tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLEAN = {k: v for k, v in os.environ.items() if not k.startswith("DIT_")}
SHIPPED = ["server.py", "dit", "ui", "data", "tools", "requirements.lock", "vendor/ffmpeg/MANIFEST.json", "vendor/decoders/MANIFEST.json"]      # what scripts/build-bundle.sh archives


def _clean(code):
    r = subprocess.run([sys.executable, "-c", "import sys, json; sys.path.insert(0, %r)\n%s" % (ROOT, code)], capture_output=True, text=True, cwd=ROOT,
                       env={**CLEAN, "HOME": CLEAN.get("HOME", "/tmp"), "PATH": "/usr/bin:/bin"}, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_strangers_defaults_hold_no_name_rules_and_nothing_breaks(tmp_path):
    (tmp_path / "a").mkdir()
    got = _clean("from dit import config, guard, choice, mediafacts, door\n"
                 "print(json.dumps({'sent': config.OTHER_SENTINELS, 're': config.NEVER_CARD_NAME_RE, 'hosts': config.HOST_SUFFIXES, 'cloud': config.CLOUD_FOLDER_NAMES, 'wh': config.WHEELHOUSE,"
                 " 'sec': config.SECRETS, 'repl': config.REPL_TOKEN_FILE, 'alias': door.ALIASES,"
                 " 'card': guard.never_card_reason(%r, '2T5-ANY', 'ARCHIVE01'), 'nb': choice.name_blocked('4TEX01'),"
                 " 'ts': config.host_name_ok('x.tailnet-example.ts.net'), 'lo': config.host_name_ok('localhost'), 'short': config.host_name_ok('studio'), 'loc': config.host_name_ok('studio.local'),"
                 " 'gd': config.on_google_drive('/Users/u/Library/CloudStorage/GoogleDriveACCOUNT/My Drive/x'), 'comfy': mediafacts.probe('/Volumes/Z/ModelLibrary/a.mov').get('error')}))" % str(tmp_path / "a"))
    assert got["sent"] == [] and got["re"] == "" and got["hosts"] == [".local"] and got["cloud"] == [] and got["wh"] == "" and got["alias"] == {}
    assert "Application Support/2T5-DIT/secrets/dit-telegram.env" in got["sec"] and "Application Support/2T5-DIT/secrets/dit-repl.env" in got["repl"]
    assert got["card"] is None and got["nb"] is None                     # the empty pattern must NOT match everything (re.match('', x) would)
    assert got["ts"] is False and got["lo"] is True and got["short"] is True and got["loc"] is True
    assert got["gd"] is True                                             # Google Drive is refused on every Mac
    assert got["comfy"] in (None, "the file is not there", "ffprobe is missing")      # no studio folder name is special


def _shipped_files():
    for rel in SHIPPED:
        p = os.path.join(ROOT, rel)
        if os.path.isfile(p):
            yield p
        else:
            for d, dirs, fs in os.walk(p):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for fn in fs:
                    yield os.path.join(d, fn)


def test_the_shipped_paths_hold_none_of_the_studios_names():
    pats = [l.rstrip("\n") for l in open(os.path.join(ROOT, "packaging", "leak-patterns.txt")) if l.strip()]
    rx = re.compile(b"|".join(p.encode() for p in pats), re.I)
    bad = []
    for p in _shipped_files():
        if os.path.basename(p) in ("ffmpeg", "ffprobe") or ".bak" in p or os.path.basename(p) == ".DS_Store":
            continue
        try:
            data = open(p, "rb").read()
        except OSError:
            continue
        m = rx.search(data)
        if m:
            bad.append((os.path.relpath(p, ROOT), m.group(0)[:40]))
    assert not bad, bad


def test_the_bundle_script_never_ships_tests_and_its_builtin_scan_covers_the_same_kinds_of_name():
    sh = open(os.path.join(ROOT, "scripts", "build-bundle.sh")).read()
    assert "--exclude '/tests/'" in sh and "tests are never shipped" in sh
    # the built-in (public tree) pattern set: drive names, e-mails, tailnet hosts, drive paths, Telegram bot ids, the secrets folder, mount sentinels
    for needle in (r"/Volumes/2[T]5", r"GoogleDrive[-]", r"2thirt[y]5", r"\.ts\.ne[t]", r"2t5-secre[t]s", r"2t5-mount-sentine[l]", r"2t5-vault-i[d]", r"\bWS-0[0-9]", r"\b4TEX?[0-9]", r"AA[A-Za-z0-9_-]{30,}"):
        assert needle in sh, needle
    assert "DIT_ALLOW_LEAKS" in sh and 'die "the leak scan found' in sh          # the stop is still there
