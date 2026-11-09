"""Release-install fixes (2026-11-10 review rr-install): release/* branch gate, restore point, maintainer env keys, plist lint before replacing, SYNC+ skip reported,
decoders found in the old folder, one version value. Same rig as test_install_deploy: FAKE HOME, fake plist, shims for launchctl & co."""
import hashlib
import os
import shutil
import sqlite3
import subprocess

from test_install_deploy import Rig, _Health, _mini_env, DUAL, LABEL, REPO

MAINT = ".private-config/dit-maintainer.env"


def _maint(rig, text):
    p = os.path.join(rig.home, MAINT)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(text)
    os.chmod(p, 0o600)


def test_a_release_branch_installs_without_force_and_other_branches_still_do_not(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build="branch=release/dit-2 commit=abcdef1\n")
        rig.put_plist(_mini_env(h.port))
        r = rig.run()
        assert r.returncode == 0, r.stdout + r.stderr
        rig2 = Rig(tmp_path / "b", build="branch=feature/x commit=abcdef1\n")
        rig2.put_plist(_mini_env(h.port))
        assert rig2.run().returncode == 1
    finally:
        h.close()


def test_a_restore_point_is_written_before_the_code_is_replaced_and_printed(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        data = rig.home + "/Library/Application Support/2T5-DIT"
        c = sqlite3.connect(data + "/dit.db"); c.execute("create table job(id integer)"); c.execute("insert into job values (7)"); c.commit(); c.close()
        open(data + "/secrets/dit-telegram.env", "w").write("T=1\n")
        os.makedirs(rig.home + "/.private-config"); open(rig.home + "/.private-config/k.env", "w").write("SECRETVALUE\n")
        env = _mini_env(h.port); env["DIT_DATA"] = data; env.pop("DIT_DATA_GUARD")
        rig.put_plist(env)
        r = rig.run()
        assert r.returncode == 0, r.stdout + r.stderr
        snaps = os.listdir(rig.home + "/Library/Application Support/2T5-DIT-state")
        snap = rig.home + "/Library/Application Support/2T5-DIT-state/" + [s for s in snaps if s.startswith("pre-install-")][0]
        assert sqlite3.connect(snap + "/dit.db").execute("select id from job").fetchall() == [(7,)]
        assert os.path.isdir(snap + "/secrets-private-config") and "restore point: " + snap in r.stdout
        assert "SECRETVALUE" not in r.stdout and "SECRETVALUE" not in r.stderr          # paths only, never contents
        assert open(data + "/dit.db", "rb").read()[:6] == b"SQLite"                    # the live database is untouched
    finally:
        h.close()


def test_a_first_install_has_nothing_to_snapshot_and_still_succeeds(tmp_path):
    rig = Rig(tmp_path, build=DUAL)
    shutil.rmtree(rig.home + "/Library/Application Support/2T5-DIT")                       # a Mac with no data at all
    r = rig.run(DIT_ROLE=None, DIT_PORT=_free())
    assert r.returncode == 0, r.stdout + r.stderr
    assert "nothing to copy" in r.stdout


def _free():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def test_every_key_of_the_maintainer_file_reaches_the_plist_even_an_unknown_future_one(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port))
        _maint(rig, "DIT_NEVER_CARD_NAME_RE='^(ARC.*)$'\nDIT_HOST_SUFFIXES=.example.net\nDIT_FUTURE_KEY_XYZ=abc\nDIT_REPL_TOKEN_FILE='%s/Library/Application Support/2T5-DIT/secrets/dit-repl.env'\n" % rig.home)
        r = rig.run()
        assert r.returncode == 0, r.stdout + r.stderr
        env = rig.installed_env()
        assert env["DIT_NEVER_CARD_NAME_RE"] == "^(ARC.*)$" and env["DIT_HOST_SUFFIXES"] == ".example.net" and env["DIT_FUTURE_KEY_XYZ"] == "abc"
        assert "^(ARC" not in r.stdout or "DIT_NEVER_CARD_NAME_RE" in r.stdout            # keys are listed by name
    finally:
        h.close()


def test_a_missing_maintainer_file_warns_loudly_and_a_missing_card_name_rule_refuses(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        env = _mini_env(h.port); env.pop("DIT_EXCLUDED_VOLUMES")
        rig.put_plist(env)
        r = rig.run()
        assert r.returncode == 0 and "maintainer env file is MISSING" in r.stdout          # warned, not silent
        rig2 = Rig(tmp_path / "b", build=DUAL)
        e2 = _mini_env(h.port); e2.pop("DIT_NEVER_CARD_NAME_RE")
        rig2.put_plist(e2)                                                                  # protects drives (A,B) but no card-name rule anywhere
        r2 = rig2.run()
        assert r2.returncode == 1 and "DIT_NEVER_CARD_NAME_RE" in r2.stdout
        assert rig2.run(DIT_INSTALL_FORCE="1").returncode == 0
    finally:
        h.close()


def test_the_token_file_is_checked_at_the_path_the_code_reads(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port))
        os.remove(rig.home + "/Library/Application Support/2T5-DIT/secrets/dit-repl.env")
        os.makedirs(rig.home + "/.private-config"); open(rig.home + "/.private-config/dit-repl.env", "w").write("DIT_REPL_TOKEN=x\n")      # the OLD path no longer counts
        r = rig.run()
        assert r.returncode == 1 and "replication token file" in r.stdout
    finally:
        h.close()


def test_a_bad_plist_stops_before_any_code_is_replaced(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port))
        shutil.copy(rig.tree + "/launchd/%s.plist.template" % LABEL, rig.tree + "/launchd/t.bak")
        t = rig.tree + "/launchd/%s.plist.template" % LABEL
        open(t, "w").write(open(t).read().replace("</dict>\n</plist>", "<key>x</key>\n</dict>\n</plist>"))      # unbalanced key: plutil -lint fails
        r = rig.run()
        assert r.returncode == 1 and "does not lint" in r.stdout
        assert not os.path.exists(rig.home + "/.2t5-dit/app/server.py")                    # the code was not copied
    finally:
        h.close()


def test_a_skipped_sync_plus_is_reported_in_the_summary(tmp_path):
    h = _Health(0)
    try:
        rig = Rig(tmp_path, build=DUAL)
        rig.put_plist(_mini_env(h.port))
        r = rig.run()
        assert r.returncode == 0 and "SYNC+ was NOT installed" in r.stdout.strip().splitlines()[-1]
    finally:
        h.close()


def test_decoders_already_in_the_old_folder_are_found_offline_without_a_download(tmp_path):
    tree = tmp_path / "tree"; home = tmp_path / "home"
    (tree / "bin").mkdir(parents=True); (tree / "vendor" / "decoders").mkdir(parents=True)
    shutil.copy(os.path.join(REPO, "bin", "fetch-decoders.sh"), tree / "bin" / "fetch-decoders.sh")
    old = home / ".2t5-dit" / "vendor" / "decoders"
    files = {}
    for rel in ("redline/REDline", "art-cmd/bin/art-cmd"):
        p = old / rel; p.parent.mkdir(parents=True); p.write_bytes(rel.encode()); p.chmod(0o755)
        files[rel] = {"sha256": hashlib.sha256(rel.encode()).hexdigest()}
    import json
    (tree / "vendor" / "decoders" / "MANIFEST.json").write_text(json.dumps({"files": files, "downloads": {"r3d": {"url": "http://127.0.0.1:9/x", "sha256": "0"}, "arri": {"url": "http://127.0.0.1:9/y", "sha256": "0"}}}))
    r = subprocess.run(["/bin/bash", str(tree / "bin" / "fetch-decoders.sh")], env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "downloading" not in r.stdout, r.stdout + r.stderr
    from dit import decoders
    assert str(old) in decoders.DECODER_DIRS[-1] or decoders.DECODER_DIRS[-1].endswith(os.path.join(".2t5-dit", "vendor", "decoders"))


def test_one_version_value_in_every_build_script():
    from dit import VERSION
    bb = open(os.path.join(REPO, "scripts", "build-bundle.sh")).read()
    assert "0.1.0-dev" not in bb and "dit/__init__.py" in bb
    for n in ("build-sync.sh", "build-player.sh"):
        s = open(os.path.join(REPO, "scripts", n)).read()
        assert ":-1.0}" not in s and "dit/__init__.py" in s
    sed = subprocess.run(["/bin/bash", "-c", "sed -n 's/^VERSION *= *[\"'\"'\"']\\([^\"'\"'\"']*\\)[\"'\"'\"'].*/\\1/p' \"$F\" | head -1"], env={"F": os.path.join(REPO, "dit", "__init__.py"), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True).stdout.strip()
    assert sed == VERSION
