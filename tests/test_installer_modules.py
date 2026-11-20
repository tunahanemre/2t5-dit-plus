"""dit/installer.py, dit/updates.py, dit/macnotify.py: new modules, tested without launchd, the network or a real notification.
Neutral names only (this file ships in the public tree)."""
import os, plistlib, sys
import pytest
from dit import installer, macnotify, updates


def _fake_bundle(root):
    rt = os.path.join(root, "Fake.app", "Contents", "Resources", "runtime")
    os.makedirs(os.path.join(rt, "python", "bin")); os.makedirs(os.path.join(rt, "app")); os.makedirs(os.path.join(rt, "site-packages"))
    open(os.path.join(rt, "python", "bin", "python3.12"), "w").write("#!/bin/sh\n")
    open(os.path.join(rt, "app", "server.py"), "w").write("print('x')\n")
    open(os.path.join(rt, "MANIFEST.json"), "w").write('{"version": "1.2.3"}')
    return os.path.join(root, "Fake.app")


class Runner:
    def __init__(self, rc=0): self.calls, self.rc = [], rc
    def __call__(self, args): self.calls.append(list(args)); return self.rc, "out"


def test_install_needs_consent_and_writes_nothing_without_it(tmp_path):
    app = _fake_bundle(str(tmp_path / "dl")); home = str(tmp_path / "h")
    with pytest.raises(installer.ConsentRequired):
        installer.install(app, home=home, load=False)
    assert not os.path.exists(home)


def test_install_copies_runtime_writes_plist_and_never_touches_real_launchagents(tmp_path):
    app = _fake_bundle(str(tmp_path / "dl")); home = str(tmp_path / "h"); r = Runner()
    res = installer.install(app, consent=True, home=home, label="test.dit.sandbox", port=2599, runner=r)
    p = installer.paths(home, "test.dit.sandbox")
    assert res["loaded"] and os.path.isfile(os.path.join(p["runtime"], "app", "server.py"))
    assert p["plist"].startswith(home) and os.path.isfile(p["plist"])
    pl = plistlib.load(open(p["plist"], "rb"))
    assert pl["Label"] == "test.dit.sandbox" and pl["ProgramArguments"][0] == os.path.join(p["runtime"], "python", "bin", "python3.12")
    env = pl["EnvironmentVariables"]
    assert env["DIT_PORT"] == "2599" and env["DIT_ROLE"] == "node" and env["DIT_SLOT"] == "0" and env["DIT_BIND_TAILNET"] == "1"
    assert env["DIT_EXCLUDED_VOLUMES"] == "" and env["DIT_SYSTEM_VOLUMES"] == "" and env["DIT_DRIVE_COPY_VOLUME"] == ""
    assert env["PATH"] == "/usr/bin:/bin:/usr/sbin:/sbin" and "homebrew" not in str(env).lower()
    assert all(v.startswith(home) or not v.startswith("/Users") for v in env.values())
    assert r.calls[-1][:2] == ["bootstrap", "gui/%d" % os.getuid()]
    assert installer.status(home, "test.dit.sandbox")["installed"]
    assert installer.status(home, "test.dit.sandbox")["version"] == "1.2.3"


def test_second_install_renames_the_old_runtime_and_plist_never_deletes(tmp_path):
    app = _fake_bundle(str(tmp_path / "dl")); home = str(tmp_path / "h")
    installer.install(app, consent=True, home=home, load=False, label="t.l")
    marker = os.path.join(installer.paths(home, "t.l")["runtime"], "marker.txt"); open(marker, "w").write("keep me")
    res = installer.install(app, consent=True, home=home, load=False, label="t.l")
    assert res["old_runtime"] and os.path.isfile(os.path.join(res["old_runtime"], "marker.txt"))
    assert os.listdir(installer.paths(home, "t.l")["removed"])


def test_uninstall_moves_plist_keeps_data_and_runtime(tmp_path):
    app = _fake_bundle(str(tmp_path / "dl")); home = str(tmp_path / "h"); r = Runner()
    installer.install(app, consent=True, home=home, load=False, label="t.l")
    p = installer.paths(home, "t.l"); open(os.path.join(p["data"], "dit.db"), "w").write("db")
    res = installer.uninstall(home=home, label="t.l", runner=r)
    assert not os.path.exists(p["plist"]) and os.path.isfile(res["plist_moved_to"])
    assert os.path.isfile(os.path.join(p["data"], "dit.db")) and os.path.isdir(p["runtime"])
    assert r.calls[0][0] == "bootout"


def test_failed_bootstrap_is_an_error_not_a_silent_success(tmp_path):
    app = _fake_bundle(str(tmp_path / "dl"))
    with pytest.raises(installer.InstallError):
        installer.install(app, consent=True, home=str(tmp_path / "h"), label="t.l", runner=Runner(rc=5))


def test_translocated_app_is_refused(tmp_path):
    with pytest.raises(installer.Translocated):
        installer.install("/private/var/folders/xx/AppTranslocation/ABC/d/2T5 DIT+.app", consent=True, home=str(tmp_path), load=False)


def test_legacy_data_folder_is_kept_when_it_exists(tmp_path):
    h = str(tmp_path); os.makedirs(os.path.join(h, "Library", "Application Support", "2T5-DIT"))
    assert installer.paths(h)["data"].endswith("2T5-DIT")
    assert installer.paths(str(tmp_path / "fresh"))["data"].endswith("2T5 DIT+")


def test_intel_mac_is_refused_plainly_but_rosetta_python_on_apple_silicon_is_fine():
    with pytest.raises(installer.UnsupportedMac) as e:
        installer.check_supported(machine="x86_64", sysctl=lambda: "")
    assert "Apple silicon" in str(e.value) and "Intel" in str(e.value)
    assert installer.check_supported(machine="x86_64", sysctl=lambda: "1") and installer.check_supported(machine="arm64")


def test_needs_repair_when_the_python_is_gone(tmp_path):
    app = _fake_bundle(str(tmp_path / "dl")); home = str(tmp_path / "h")
    installer.install(app, consent=True, home=home, load=False, label="t.l")
    os.remove(os.path.join(installer.paths(home, "t.l")["runtime"], "python", "bin", "python3.12"))
    assert installer.status(home, "t.l")["needs_repair"]


# ---- updates ----------------------------------------------------------------------------------------------------------------------
class Store(dict):
    def set(self, k, v): self[k] = v


def test_version_compare():
    assert updates.is_newer("v1.0.3", "1.0.2") and not updates.is_newer("v1.0.2", "1.0.2") and not updates.is_newer("1.0.1", "1.0.2")
    assert updates.is_newer("v1.1.0", "1.0.9") and updates.is_newer("v2", "1.9.9")
    assert updates.is_newer("1.0.0", "1.0.0-rc1") and not updates.is_newer("garbage", "1.0.0")


def test_check_once_a_day_and_remembers_etag():
    s, calls, t = Store(), [], [1e9]
    def fetch(url, etag): calls.append((url, etag)); return 200, 'W/"a"', [{"tag_name": "v1.0.3", "html_url": "https://github.com/o/r/releases/tag/v1.0.3"}]
    r = updates.check(s, "1.0.2", fetch=fetch, now=lambda: t[0])
    assert r["checked"] and r["available"] and r["tag"] == "v1.0.3" and len(calls) == 1
    assert not updates.check(s, "1.0.2", fetch=fetch, now=lambda: t[0] + 3600)["checked"] and len(calls) == 1      # not due
    updates.check(s, "1.0.2", fetch=fetch, now=lambda: t[0] + 90000)
    assert calls[1][1] == 'W/"a"'                                                                                  # ETag sent back
    updates.dismiss(s)
    assert not updates.check(s, "1.0.2", fetch=fetch, now=lambda: t[0] + 200000)["available"]


def test_errors_are_swallowed_and_opt_out_sends_nothing(monkeypatch):
    def boom(url, etag): raise OSError("offline")
    s = Store()
    r = updates.check(s, "1.0.0", fetch=boom, now=lambda: 1e9)
    assert r["checked"] and not r["available"]
    called = []
    s2 = Store(update_check="0")
    updates.check(s2, "1.0.0", fetch=lambda *a: called.append(a), now=lambda: 1e9)
    assert not called
    monkeypatch.setenv("DIT_UPDATE_CHECK", "0")
    updates.check(Store(), "1.0.0", fetch=lambda *a: called.append(a), now=lambda: 1e9)
    assert not called


def test_busy_offload_skips_the_check():
    called = []
    updates.check(Store(), "1.0.0", busy=lambda: True, fetch=lambda *a: called.append(a), now=lambda: 1e9)
    assert not called


def test_user_agent_is_generic_and_nothing_personal_is_in_the_module():
    src = open(updates.__file__).read()
    assert updates.USER_AGENT == "2T5-DIT-Plus"
    assert "@" not in src.replace("@", "", 0).split("USER_AGENT =")[1].split("\n")[0]
    for bad in ("gmail", "Library/", "getpass", "gethostname", "uuid"):
        assert bad not in src.split('"""', 2)[2], bad


def test_prerelease_is_offered_only_to_a_prerelease_user_and_drafts_never():
    feed = [{"tag_name": "v9.0.0", "prerelease": True, "html_url": "https://github.com/o/r"}, {"tag_name": "v9.1.0", "draft": True}]
    s = Store()
    updates.check(s, "1.0.0", fetch=lambda u, e: (200, "x", feed), now=lambda: 1e9)
    assert not s.get("update_latest_tag")                                       # a stable user is never offered a pre-release, nor a draft
    s = Store()
    r = updates.check(s, "0.2.0", fetch=lambda u, e: (200, "x", feed), now=lambda: 1e9)
    assert r["tag"] == "v9.0.0" and r["available"]                              # a 0.x user is on a pre-release: offered, the draft still is not


# ---- macnotify --------------------------------------------------------------------------------------------------------------------
def test_text_travels_as_an_argument_not_as_script_source():
    seen = []
    evil = 'x" & (do shell script "touch /tmp/pwn") & "'
    assert macnotify.notify("T", evil, runner=lambda cmd: seen.append(cmd) or True)
    cmd = seen[0]
    script = [cmd[i + 1] for i, c in enumerate(cmd) if c == "-e"]
    assert not any("pwn" in line for line in script) and evil in cmd


def test_leading_dash_and_control_chars_are_cleaned():
    seen = []
    macnotify.notify("-e", "a\x00b\n-x", runner=lambda c: seen.append(c) or True)
    assert seen[0][-3] == " " or not seen[0][-3].startswith("-")
    assert "\x00" not in "".join(seen[0])


class FakeDb:
    def __init__(self, rows): self.rows, self.ran = rows, []
    def q(self, sql, args=()): return self.rows
    def run(self, sql, args=()): self.ran.append(args)
    def now(self): return "2026-01-01T00:00:00"


def test_flush_marks_shown_and_digests_a_backlog():
    rows = [{"id": i, "level": "warn", "text": "t%d" % i, "card_key": "A"} for i in range(1, 4)]
    db = FakeDb(rows); shown = []
    assert macnotify.flush_pending(db, runner=lambda c: shown.append(c) or True) == 3 and len(shown) == 3 and len(db.ran) == 3
    many = FakeDb([{"id": i, "level": "info", "text": "t", "card_key": None} for i in range(9)]); shown.clear()
    assert macnotify.flush_pending(many, runner=lambda c: shown.append(c) or True) == 9 and len(shown) == 1


def test_the_tailnet_listener_binds_only_while_tailscale_gives_this_mac_an_address(monkeypatch):
    """The installed app sets DIT_BIND_TAILNET=1: server.tailnet_loop still binds nothing until a tailnet address exists, and binds exactly that one address, read-only."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import server

    class Stop(Exception):
        pass

    def run(ips):
        bound, seq = [], iter(ips)
        monkeypatch.setattr(server, "tailnet_ip", lambda: next(seq))
        monkeypatch.setattr(server, "serve", lambda ip, port, handler: bound.append((ip, handler)))
        calls = {"n": 0}
        def sleep2(_):
            calls["n"] += 1
            if calls["n"] >= len(ips):
                raise Stop
        monkeypatch.setattr(server.time, "sleep", sleep2)
        with pytest.raises(Stop):
            server.tailnet_loop()
        return bound

    assert run([None, None, None]) == []                                      # Tailscale not running: nothing listens
    b = run([None, "100.64.0.7", "100.64.0.7"])                              # it starts later: one bind, the read-only handler, not again
    assert [x[0] for x in b] == ["100.64.0.7"] and b[0][1] is server.RO


def test_failure_keeps_the_alert_pending():
    db = FakeDb([{"id": 1, "level": "bad", "text": "x", "card_key": None}])
    assert macnotify.flush_pending(db, runner=lambda c: False) == 0 and not db.ran
