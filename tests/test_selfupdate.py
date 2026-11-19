"""the daily update check (dit/updates.py) and the click-only install (dit/selfupdate.py), on a FAKE local release feed and a FAKE disk image.
Hermetic: the feed is a local http.server on 127.0.0.1, the dmg is a few bytes, hdiutil / codesign / launchd / the health port are replaced. No call reaches GitHub; no real update touches any install.
Also covers (PRAGMA user_version, pre-migrate backup, downgrade refusal)."""
import hashlib, http.server, json, os, plistlib, shutil, sqlite3, sys, threading, time, urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import testenv  # noqa: F401
from dit import db, installer, selfupdate, updates


class Store(dict):
    def set(self, k, v): self[k] = v


# ---- a fake GitHub: serves one releases page, counts requests, remembers the headers ---------------------------------------------------------------------
class Feed:
    def __init__(self, releases, etag='"e1"'):
        self.releases, self.etag, self.hits, self.agents, self.mode = releases, etag, 0, [], "ok"
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                outer.hits += 1
                outer.agents.append(self.headers.get("User-Agent"))
                if outer.mode == "500":
                    self.send_response(500); self.end_headers(); return
                if self.headers.get("If-None-Match") == outer.etag:
                    self.send_response(304); self.end_headers(); return
                b = json.dumps(outer.releases).encode()
                self.send_response(200); self.send_header("ETag", outer.etag); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.api = "http://127.0.0.1:%d/%%s" % self.srv.server_address[1]

    def close(self):
        self.srv.shutdown(); self.srv.server_close()


def rel(tag, **kw):
    ver = tag.lstrip("v")
    base = "https://github.com/%s/releases/download/%s/" % (updates.REPO, tag)
    return {"tag_name": tag, "html_url": "https://github.com/%s/releases/tag/%s" % (updates.REPO, tag),
            "assets": [{"name": updates.DMG % ver, "browser_download_url": base + updates.DMG % ver}, {"name": updates.SUMS, "browser_download_url": base + updates.SUMS}], **kw}


@pytest.fixture
def feed(monkeypatch):
    f = Feed([rel("v0.3.0", prerelease=True), rel("v0.2.5", prerelease=True), rel("v0.4.0", draft=True)])
    monkeypatch.setattr(updates, "API", f.api)
    monkeypatch.delenv("DIT_UPDATE_CHECK", raising=False)
    yield f
    f.close()


def test_one_request_per_24_hours_and_a_304_costs_nothing_new(feed):
    s, t = Store(), [1e9]
    r = updates.check(s, "0.2.0", now=lambda: t[0], repo=updates.REPO)
    assert feed.hits == 1 and r["available"] and r["tag"] == "v0.3.0"                       # highest SemVer, the draft ignored, a 0.x user is offered a pre-release
    assert r["asset"].endswith(updates.DMG % "0.3.0") and r["sums"].endswith(updates.SUMS)
    for dt in (60, 3600, 80000):
        updates.check(s, "0.2.0", now=lambda: t[0] + dt, repo=updates.REPO)
    assert feed.hits == 1                                                                  # not due: no request at all
    r = updates.check(s, "0.2.0", now=lambda: t[0] + 90000, repo=updates.REPO)
    assert feed.hits == 2 and r["tag"] == "v0.3.0" and r["available"]                      # 304: the stored answer stands


def test_the_user_agent_is_one_constant_generic_string(feed):
    s = Store()
    updates.check(s, "0.2.0", now=lambda: 1e9, repo=updates.REPO)
    updates.check(s, "0.2.0", now=lambda: 1e9 + 90000, repo=updates.REPO, force=True)
    assert set(feed.agents) == {"2T5-DIT-Plus"} and updates.USER_AGENT == "2T5-DIT-Plus"


def test_opt_out_sends_zero_requests(feed, monkeypatch):
    updates.check(Store(update_check="0"), "0.2.0", now=lambda: 1e9, repo=updates.REPO)
    monkeypatch.setenv("DIT_UPDATE_CHECK", "0")
    updates.check(Store(), "0.2.0", now=lambda: 1e9, repo=updates.REPO, force=True)
    assert feed.hits == 0


def test_errors_are_quiet_and_fast(feed):
    feed.mode = "500"
    t0 = time.time()
    r = updates.check(Store(), "0.2.0", now=lambda: 1e9, repo=updates.REPO)
    assert time.time() - t0 < 3.5 and not r["available"]
    t0 = time.time()
    r = updates.check(Store(), "0.2.0", fetch=lambda u, e: (_ for _ in ()).throw(OSError("offline")), now=lambda: 1e9)      # offline
    assert time.time() - t0 < 3.5 and r["checked"] and not r["available"]
    closed = updates.API
    updates.API = "http://127.0.0.1:9/%s"                                                 # nothing listens: refused at once
    try:
        assert not updates.check(Store(), "0.2.0", now=lambda: 1e9, repo=updates.REPO)["available"]
    finally:
        updates.API = closed


def test_a_stable_user_is_not_offered_a_prerelease_and_semver_order_is_real():
    assert updates.pick([rel("v1.0.0-rc.1", prerelease=True)], "1.0.0") is None
    assert updates.pick([rel("v1.0.0-rc.1", prerelease=True), rel("v1.0.0-rc.2", prerelease=True)], "1.0.0-rc.1")["tag_name"] == "v1.0.0-rc.2"
    assert updates.is_newer("v1.0.0", "1.0.0-rc.2") and updates.is_newer("v0.10.0", "0.9.0") and not updates.is_newer("v0.2.0", "0.2.0")


def test_assets_must_be_this_repositorys_release_downloads():
    r = rel("v0.3.0"); r["assets"][0]["browser_download_url"] = "https://evil.example/" + updates.DMG % "0.3.0"
    assert updates.assets_of(r)[0] == "" and updates.assets_of(r)[1].endswith(updates.SUMS)
    assert selfupdate.host_ok("https://objects.githubusercontent.com/x") and selfupdate.host_ok("https://github.com/x")
    assert not selfupdate.host_ok("http://github.com/x") and not selfupdate.host_ok("https://github.com.evil.example/x") and not selfupdate.host_ok("https://evil.example/github.com")


def test_the_download_exists_only_behind_the_click_route():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert not __import__("re").search(r"^\s*(from|import)[^\n]*selfupdate", open(updates.__file__).read(), __import__("re").M)      # the daily check can never reach the download
    srv = open(os.path.join(root, "server.py")).read()
    assert srv.count("selfupdate.start_updater(") == 1 and "selfupdate.apply_update" not in srv and "selfupdate._download" not in srv
    i = srv.index("selfupdate.start_updater(")
    assert '@route("POST", "/api/update/install")' in srv[:i] and "/api/update/install" in srv.split("OWNER_POST = {", 1)[1].split("}", 1)[0]       # page token + owner rules
    # nothing else in the package imports the module
    for fn in os.listdir(os.path.join(root, "dit")):
        if fn.endswith(".py") and fn != "selfupdate.py":
            assert not __import__("re").search(r"^\s*(from|import)[^\n]*selfupdate", open(os.path.join(root, "dit", fn)).read(), __import__("re").M), fn


# ---- the install, on a fake dmg ---------------------------------------------------------------------------------------------------------------------
def make_app(path, version, marker):
    rt = os.path.join(path, "Contents", "Resources", "runtime")
    os.makedirs(os.path.join(rt, "python", "bin")); os.makedirs(os.path.join(rt, "app"))
    open(os.path.join(rt, "python", "bin", "python3.12"), "w").write("#!/bin/sh\n")
    open(os.path.join(rt, "app", "marker.txt"), "w").write(marker)
    json.dump({"version": version}, open(os.path.join(rt, "MANIFEST.json"), "w"))


class Rig:
    def __init__(self, tmp, new_version="0.3.0", good_hash=True):
        self.home = str(tmp / "home"); self.tmp = tmp
        self.p = installer.paths(self.home)
        os.makedirs(self.p["support"]); os.makedirs(os.path.dirname(self.p["plist"]))
        self.app = str(tmp / "Applications" / "2T5 DIT+.app")
        make_app(self.app, "0.2.0", "old-app")
        os.makedirs(self.p["runtime"]); shutil.copytree(os.path.join(self.app, "Contents", "Resources", "runtime"), self.p["runtime"], dirs_exist_ok=True)
        self.old_plist = {"Label": installer.DEFAULT_LABEL, "ProgramArguments": ["/old/python", "/old/server.py"], "EnvironmentVariables": {"DIT_PORT": "2560", "DIT_STUDIO_KEY": "keep-me"}}
        plistlib.dump(self.old_plist, open(self.p["plist"], "wb"))
        json.dump({"app_path": self.app, "port": 2560, "version": "0.2.0"}, open(self.p["state"], "w"))
        # the fake feed: files a "download" copies from
        self.srcdir = tmp / "feed"; self.srcdir.mkdir()
        self.new_version = new_version
        self.dmg_name = updates.DMG % new_version
        (self.srcdir / self.dmg_name).write_bytes(b"fake dmg bytes " + new_version.encode())
        h = hashlib.sha256((self.srcdir / self.dmg_name).read_bytes()).hexdigest() if good_hash else "0" * 64
        (self.srcdir / updates.SUMS).write_text("%s  %s\n" % (h, self.dmg_name))
        self.mnt = tmp / "mnt"; make_app(str(self.mnt / "2T5 DIT+.app"), new_version, "new-app")
        r = rel("v" + new_version)
        self.store = Store(update_latest_tag="v" + new_version, update_asset_url=r["assets"][0]["browser_download_url"], update_sums_url=r["assets"][1]["browser_download_url"])
        self.fetched, self.ctl, self.audit, self.codesign_rc = [], [], [], 0
        self.health_ok = True

    def fetch_file(self, url, dest, cap):
        self.fetched.append(url)
        shutil.copy(str(self.srcdir / url.rsplit("/", 1)[-1]), dest)

    def runner(self, args):
        if "--verify" in args:
            return self.codesign_rc, "", "invalid" if self.codesign_rc else ""
        return 0, "Signature=adhoc\n", "TeamIdentifier=not set"

    def health(self, port):
        if not self.health_ok:
            return None if os.path.isfile(os.path.join(self.p["runtime"], "app", "marker.txt")) and open(os.path.join(self.p["runtime"], "app", "marker.txt")).read() == "new-app" else {"ok": True, "version": "0.2.0", "schema": 1}
        v = open(os.path.join(self.p["runtime"], "MANIFEST.json")).read()
        return {"ok": True, "version": json.loads(v)["version"], "schema": 1}

    def apply(self, **kw):
        return selfupdate.apply_update(self.store, "0.2.0", home=self.home, runner=self.runner, fetch_file=self.fetch_file, mount=lambda dmg: str(self.mnt), detach=lambda mp: None,
                                       copy_app=lambda s, d: shutil.copytree(s, d, symlinks=True), install=lambda *a, **k: installer.install(*a, **{**k, "load": False, "runner": None}),
                                       launchctl=lambda a: (self.ctl.append(a) or (0, "")), health=self.health, sleep=lambda s: None, audit=lambda action, **k: self.audit.append((action, k)),
                                       health_wait=2, **kw)


def test_a_good_update_swaps_the_app_keeps_the_old_aside_and_keeps_the_launch_keys(tmp_path):
    r = Rig(tmp_path)
    res = r.apply()
    assert res["ok"] and not res["rollback"] and res["from"] == "0.2.0" and res["to"] == "0.3.0"
    assert open(os.path.join(r.app, "Contents", "Resources", "runtime", "app", "marker.txt")).read() == "new-app"
    assert open(os.path.join(res["old_app"], "Contents", "Resources", "runtime", "app", "marker.txt")).read() == "old-app" and "/removed/app-0.2.0-" in res["old_app"]      # moved aside, not deleted
    env = plistlib.load(open(r.p["plist"], "rb"))["EnvironmentVariables"]
    assert env["DIT_STUDIO_KEY"] == "keep-me"                                              # every DIT_* key of the old launch file survives
    assert len(r.audit) == 1 and r.audit[0][0] == "update_install" and r.audit[0][1]["ok"] is True and r.audit[0][1]["rollback"] is False
    assert [u.rsplit("/", 1)[-1] for u in r.fetched] == [updates.SUMS, r.dmg_name]          # exactly the two named files, nothing else


def test_a_bad_hash_installs_nothing(tmp_path):
    r = Rig(tmp_path, good_hash=False)
    with pytest.raises(selfupdate.UpdateError) as e:
        r.apply()
    assert e.value.code == "bad_hash"
    assert open(os.path.join(r.app, "Contents", "Resources", "runtime", "app", "marker.txt")).read() == "old-app"
    assert not os.path.exists(r.p["removed"]) and plistlib.load(open(r.p["plist"], "rb")) == r.old_plist and not r.ctl
    assert len(r.audit) == 1 and r.audit[0][1]["ok"] is False


def test_a_bad_signature_installs_nothing(tmp_path):
    r = Rig(tmp_path); r.codesign_rc = 1
    with pytest.raises(selfupdate.UpdateError) as e:
        r.apply()
    assert e.value.code == "bad_signature" and open(os.path.join(r.app, "Contents", "Resources", "runtime", "app", "marker.txt")).read() == "old-app"


def test_a_different_signer_is_refused_when_the_installed_app_has_a_real_identity(tmp_path):
    r = Rig(tmp_path)
    def runner(args):
        if "--verify" in args:
            return 0, "", ""
        return 0, "", "TeamIdentifier=%s" % ("TEAMAAAAAA" if args[-1] == r.app else "TEAMBBBBBB")
    r.runner = runner
    with pytest.raises(selfupdate.UpdateError) as e:
        r.apply()
    assert e.value.code == "other_signer"


def test_a_failed_health_check_rolls_back_and_the_audit_says_so(tmp_path):
    r = Rig(tmp_path)
    r.health_ok = False
    res = r.apply()
    assert not res["ok"] and res["rollback"] is True and res["reason"] == "health_failed"
    assert open(os.path.join(r.app, "Contents", "Resources", "runtime", "app", "marker.txt")).read() == "old-app"          # the old app is back
    assert json.load(open(os.path.join(r.p["runtime"], "MANIFEST.json")))["version"] == "0.2.0"                              # and the old runtime
    assert plistlib.load(open(r.p["plist"], "rb")) == r.old_plist                                                             # and the old launch file
    assert any("bootstrap" in a for a in r.ctl)                                                                               # reloaded by its own label
    assert len(r.audit) == 1 and r.audit[0][1]["rollback"] is True and r.audit[0][1]["ok"] is False


def test_refused_while_a_job_runs_and_on_a_source_install_and_when_not_newer(tmp_path):
    r = Rig(tmp_path)
    with pytest.raises(selfupdate.UpdateError) as e:
        r.apply(busy=lambda: True)
    assert e.value.code == "busy" and not r.fetched
    os.rename(r.p["state"], r.p["state"] + ".x")
    with pytest.raises(selfupdate.UpdateError) as e:
        r.apply()
    assert e.value.code == "not_an_app_install" and not r.fetched
    r2 = Rig(tmp_path / "b")
    r2.store["update_latest_tag"] = "v0.2.0"
    with pytest.raises(selfupdate.UpdateError) as e:
        r2.apply()
    assert e.value.code == "not_newer"


def test_the_install_step_refuses_any_other_owner_or_repository(tmp_path):
    for bad in ("https://github.com/someone-else/2t5-dit-plus/releases/download/v0.3.0/", "https://github.com/%s-fork/releases/download/v0.3.0/" % updates.REPO.split("/")[0] + "x/"):
        r = Rig(tmp_path / ("b%d" % len(bad)))
        r.store["update_asset_url"] = bad + updates.DMG % "0.3.0"
        r.store["update_sums_url"] = bad + updates.SUMS
        with pytest.raises(selfupdate.UpdateError) as e:
            r.apply()
        assert e.value.code == "no_asset" and not r.fetched


def test_the_updater_is_a_separate_one_shot_job(tmp_path):
    r = Rig(tmp_path)
    ctl = []
    out = selfupdate.start_updater(r.store, "0.2.0", home=r.home, launchctl=lambda a: (ctl.append(a) or (0, "")))
    assert out["job"] == installer.DEFAULT_LABEL + ".updater"
    job = plistlib.load(open(os.path.join(r.p["support"], "updates", installer.DEFAULT_LABEL + ".updater.plist"), "rb"))
    assert job["KeepAlive"] is False and job["RunAtLoad"] is True and "dit.selfupdate" in job["ProgramArguments"] and job["EnvironmentVariables"]["DIT_STUDIO_KEY"] == "keep-me"
    assert any(a[0] == "bootstrap" for a in ctl)


def test_no_test_here_reaches_the_network(monkeypatch, tmp_path):
    def nope(*a, **k): raise AssertionError("network used")
    monkeypatch.setattr(selfupdate.urllib.request, "build_opener", nope)
    r = Rig(tmp_path)
    assert r.apply()["ok"]                                                                 # the fake fetch_file is used, never selfupdate._download


# ---- one numbered schema version ------------------------------------------------------------------------------------------------------
def _fresh(tmp_path, name="d"):
    d = tmp_path / name; d.mkdir()
    return str(d / "dit.db")


def test_a_new_database_gets_the_version_and_no_backup(tmp_path):
    p = _fresh(tmp_path); db.init(p)
    assert db.schema_version() == db.SCHEMA_VERSION == 1 and not os.path.exists(os.path.join(os.path.dirname(p), "pre-migrate"))


def test_an_old_database_is_copied_before_it_is_migrated_and_numbered(tmp_path):
    p = _fresh(tmp_path); db.init(p)
    c = sqlite3.connect(p); c.execute("PRAGMA user_version=0"); c.execute("INSERT INTO setting(key,value) VALUES('keep','\"me\"')"); c.commit(); c.close()
    db._local.__dict__.clear()
    db.init(p)
    d = os.path.join(os.path.dirname(p), "pre-migrate")
    copies = [f for f in os.listdir(d) if f.endswith(".db")]
    assert len(copies) == 1 and copies[0].startswith("dit-v0-to-v1-")
    b = sqlite3.connect(os.path.join(d, copies[0])); assert b.execute("SELECT value FROM setting WHERE key='keep'").fetchone()[0] == '"me"'; assert b.execute("PRAGMA user_version").fetchone()[0] == 0; b.close()
    assert db.schema_version() == 1 and db.get_setting("keep") == "me"


def test_a_newer_database_is_refused_and_left_untouched(tmp_path):
    p = _fresh(tmp_path); db.init(p)
    c = sqlite3.connect(p); c.execute("PRAGMA user_version=%d" % (db.SCHEMA_VERSION + 1)); c.commit(); c.close()
    before = hashlib.sha256(open(p, "rb").read()).hexdigest()
    db._local.__dict__.clear()
    with pytest.raises(db.SchemaTooNew) as e:
        db.init(p)
    assert "newer version" in str(e.value) and not os.path.exists(os.path.join(os.path.dirname(p), "pre-migrate"))
    c = sqlite3.connect(p); assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION + 1; c.close()
    db._local.__dict__.clear()
    db.init(_fresh(tmp_path, "again"))                                                     # leave a usable db for the next test
