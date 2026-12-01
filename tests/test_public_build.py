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
    assert got["sent"] == [] and got["re"] == "" and got["hosts"] == [".local", ".ts.net"] and got["cloud"] == [] and got["wh"] == "" and got["alias"] == {}
    assert "Application Support/2T5-DIT/secrets/dit-telegram.env" in got["sec"] and "Application Support/2T5-DIT/secrets/dit-repl.env" in got["repl"]
    assert got["card"] is None and got["nb"] is None                     # the empty pattern must NOT match everything (re.match('', x) would)
    assert got["ts"] is True and got["lo"] is True and got["short"] is False and got["loc"] is False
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
    pf = os.path.join(ROOT, "packaging", "leak-patterns.txt")
    if os.path.isfile(os.path.join(ROOT, "scripts", "history-rewrite.py")):
        pytest.skip("this is the maintainer's SOURCE tree: the studio's names in its comments and strings are removed by scripts/history-rewrite.py, and the history leak gate "
                    "(packaging/leak-gate-history.py, tests/test_leak_gate_history.py) runs on that rewrite's OUTPUT; the scan below can only pass on the rewritten tree")
    if not os.path.isfile(pf):
        pytest.skip("the maintainer pattern file is not part of the public tree (the build falls back to the neutral built-in patterns)")
    pats = [l.rstrip("\n") for l in open(pf) if l.strip() and not l.startswith("#")]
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


def test_signing_changes_the_hash_so_the_bundle_manifest_is_repinned_and_tool_resolves(tmp_path):
    """The DMG bug: ad hoc signing rewrites ffmpeg, meta.tool() re-hashes against the manifest, so tool() was None in the bundled app. ffpin writes the POST-sign hash; toolcheck proves tool() resolves."""
    import hashlib, shutil
    sys.path.insert(0, os.path.join(ROOT, "packaging"))
    import bundle_tools
    rt = tmp_path / "runtime"
    ff = rt / "app" / "vendor" / "ffmpeg"
    ff.mkdir(parents=True)
    shutil.copy(os.path.join(ROOT, "vendor", "ffmpeg", "MANIFEST.json"), ff / "MANIFEST.json")
    for n in ("ffmpeg", "ffprobe"):
        (ff / n).write_bytes(b"#!/bin/sh\necho x\n"); os.chmod(ff / n, 0o755)          # stands in for the SIGNED binary: its bytes are not the pinned ones
    (rt / "MANIFEST.json").write_text("{}")
    assert bundle_tools.cmd_ffpin(str(rt)) == 0
    man = json.load(open(ff / "MANIFEST.json"))["files"]
    for n in ("ffmpeg", "ffprobe"):
        assert man[n]["sha256"] == hashlib.sha256((ff / n).read_bytes()).hexdigest() and man[n]["pre_sign_sha256"] != man[n]["sha256"]
    assert json.load(open(rt / "MANIFEST.json"))["ffmpeg_sha256"]["ffmpeg"] == man["ffmpeg"]["sha256"]
    # tool() must resolve with the re-pinned manifest and must NOT with the old pin
    code = "import sys, json; sys.path.insert(0, %r); from dit import meta; print(json.dumps([meta.tool('ffmpeg'), meta.tool('ffprobe')]))" % ROOT
    ok = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**CLEAN, "DIT_VENDOR_FFMPEG": str(ff)})
    assert json.loads(ok.stdout) == [str(ff / "ffmpeg"), str(ff / "ffprobe")], ok.stderr
    old = tmp_path / "old"; shutil.copytree(ff, old)
    m = json.load(open(old / "MANIFEST.json"))
    for n in ("ffmpeg", "ffprobe"):
        m["files"][n]["sha256"] = m["files"][n]["pre_sign_sha256"]
    json.dump(m, open(old / "MANIFEST.json", "w"))
    bad = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**CLEAN, "DIT_VENDOR_FFMPEG": str(old)})
    assert json.loads(bad.stdout) == [None, None]                          # the bug, reproduced
    sh = open(os.path.join(ROOT, "scripts", "build-bundle.sh")).read()
    assert sh.index(' ffpin "$RT"') < sh.index('codesign --force --timestamp=none -s - "$APP" >/dev/null') < sh.index(' toolcheck "$RT"')
    r = subprocess.run([sys.executable, "-m", "dit.meta", "--selftest"], capture_output=True, text=True, cwd=ROOT, env={**CLEAN, "DIT_VENDOR_FFMPEG": str(old)})
    assert r.returncode == 1 and "NONE" in r.stdout


def test_the_bundle_script_never_ships_tests_and_its_builtin_scan_covers_the_same_kinds_of_name():
    sh = open(os.path.join(ROOT, "scripts", "build-bundle.sh")).read()
    assert "--exclude '/tests/'" in sh and "tests are never shipped" in sh
    # the built-in (public tree) pattern set: drive names, e-mails, tailnet hosts, drive paths, Telegram bot ids, the secrets folder, mount sentinels
    # (generic only: his specific strings live in the maintainer pattern file, never in this public script)
    for needle in (r"GoogleDrive[-]", r"\.tail[0-9a-f]{4,}\.ts\.ne[t]", r"/Library/CloudStorage", r"\bASK-[0-9]{3,}", r"\bSTD-[a-z]+-[0-9]{3}", r"claude\.ai/code/sessio[n]", r"AA[A-Za-z0-9_-]{30,}", r"PRIVATE KE[Y]"):
        assert needle in sh, needle
    assert "DIT_ALLOW_LEAKS" in sh and 'die "the leak scan found' in sh          # the stop is still there
