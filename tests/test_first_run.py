"""First-run check (dit/firstrun.py): every item faked missing, the per-Mac marker, the auto install with a FAKE download, gating, the generated page. Nothing real is uninstalled or installed:
every probe goes through the module's seams, installs write into a temp folder, downloads are replaced."""
import hashlib, io, json, os, types, urllib.error, urllib.request, zipfile
import pytest
from helpers_lite import lite
from pfix import drain
from dit import firstrun as fr, db, dailies, decoders, meta, config, power, audit
import server

IDS = [f.__name__[2:] for f in fr.PROBES]
SHA = lambda b: hashlib.sha256(b).hexdigest()


@pytest.fixture
def fx(lite, monkeypatch, tmp_path):
    """A Mac where EVERYTHING is present, and the seams to take things away one by one."""
    home = tmp_path / "home"; home.mkdir()
    exe = {}
    for n in ("claude", "gemini", "codex"):
        d = home / ".local" / "bin"; d.mkdir(parents=True, exist_ok=True)
        (d / n).write_text("#!/bin/sh\necho 1.2.3\n"); (d / n).chmod(0o755); exe[n] = str(d / n)
    present = {"/Library/Apple/usr/share/rosetta/rosetta", str(home / ".claude" / ".credentials.json")}
    st = types.SimpleNamespace(home=str(home), present=present, specs={"xxhash", "reportlab", "ascmhl", "numpy", "aaf2"}, clt="/Library/Developer/CommandLineTools", macos="15.1", arch="arm64",
                               ts="Running", keychain=set(), wheelhouse=True)
    vend = tmp_path / "vendor"; vend.mkdir()
    ff = {n: (b"fake-" + n.encode()) for n in ("ffmpeg", "ffprobe")}
    for n, b in ff.items():
        (vend / n).write_bytes(b); (vend / n).chmod(0o755)
    (vend / "MANIFEST.json").write_text(json.dumps({"version": "9.9", "files": {n: {"url": "http://x/%s.zip" % n, "sha256": SHA(b), "zip_sha256": "z"} for n, b in ff.items()}}))
    monkeypatch.setattr(meta, "VENDOR", str(vend)); meta._vendor_ok.clear()
    dd = tmp_path / "dec"
    for rel in (decoders.REDLINE_REL, decoders.ARTCMD_REL):
        p = dd / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"tool-" + rel.encode()); p.chmod(0o755)
    monkeypatch.setenv("DIT_DECODERS_DIR", str(dd))
    monkeypatch.setattr(decoders, "DECODER_DIRS", [])                       # never look at this Mac's real decoder folders
    monkeypatch.setattr(decoders, "_manifest", lambda: {rel: {"sha256": SHA(b"tool-" + rel.encode())} for rel in (decoders.REDLINE_REL, decoders.ARTCMD_REL)})
    monkeypatch.setattr(decoders, "tool_version", lambda fam: "1.0")
    monkeypatch.setattr(decoders, "braw_lib", lambda: "/lib")
    monkeypatch.setattr(decoders, "_sdk_include", lambda: "/inc")
    monkeypatch.setattr(decoders, "braw_bin", lambda build=True: "/bin/braw2raw")
    monkeypatch.setattr(fr, "_home", lambda: st.home)
    monkeypatch.setattr(fr, "_exists", lambda p: p in st.present or (p.startswith(st.clt) if st.clt else False) or p == "/Library/Developer/CommandLineTools/usr/bin/clang++")
    monkeypatch.setattr(fr, "_spec", lambda n: n in st.specs)
    monkeypatch.setattr(fr, "_mac_ver", lambda: st.macos)
    monkeypatch.setattr(fr, "_arch", lambda: st.arch)
    monkeypatch.setattr(fr, "_wheelhouse", lambda: "/wh" if st.wheelhouse else None)
    monkeypatch.setattr(fr, "_which", lambda name, extra=(): exe.get(name) if name in exe and name not in getattr(st, "no_cli", ()) else None)
    monkeypatch.setattr(fr, "_keychain", lambda svc, acct: (svc, acct) in st.keychain or (svc == "Claude Code-credentials" and False))
    monkeypatch.setattr(fr, "_pkg_version", lambda p: "1.0")
    monkeypatch.setattr(fr, "_version_of", lambda path, args=("--version",): "1.2.3")

    def cmd(argv, timeout=5):
        if argv[0].endswith("xcode-select"):
            return (0, st.clt) if st.clt else (2, "error")
        if argv[0].endswith("Tailscale") or argv[0].endswith("tailscale"):
            return 0, json.dumps({"BackendState": st.ts})
        return None
    monkeypatch.setattr(fr, "_cmd", cmd)
    monkeypatch.setattr(fr, "_clt_path", lambda: st.clt)
    monkeypatch.setattr(fr, "_is_exe", lambda p: p == "/Applications/Tailscale.app/Contents/MacOS/Tailscale" and st.ts is not None)
    monkeypatch.setattr(fr, "_read1", lambda p: None)
    monkeypatch.setenv("DIT_MAC_ID", "MAC-A")
    fr._ts_cache.update(t=0, v=None)
    fr.invalidate()
    st.vend, st.dec, st.lite, st.ff, st.exe = vend, dd, lite, ff, exe
    return st


def get(it, i):
    return next(x for x in it["items"] if x["id"] == i)


def doc():
    return fr.deps_doc(refresh=True)


def test_everything_present_is_all_ok_and_the_contract_shape(fx):
    d = doc()
    assert set(i["id"] for i in d["items"]) == set(IDS) and d["product"] == "2T5 DIT+"
    for k in ("mac", "first_run", "items", "setup_needed"):
        assert k in d
    for it in d["items"]:
        assert set(["id", "name", "required", "needed_for", "status", "version", "found_at", "how"]) <= set(it)
        assert it["how"]["kind"] in ("auto", "link", "settings", "command") and it["how"]["label"]
        assert it["status"] in ("ok", "missing", "outdated", "broken", "unknown")
    unk = {i["id"] for i in d["items"] if i["status"] != "ok"}
    assert unk <= {"removable_volumes", "local_network", "notifications", "full_disk_access"}      # permissions macOS will not tell us about are `unknown`, never a guess
    assert {i["id"] for i in d["items"] if i["required"]} == {"python_runtime", "python_parts", "ffmpeg", "removable_volumes"}


def test_each_item_faked_missing(fx, monkeypatch):
    # python parts / numpy / aaf2
    fx.specs -= {"xxhash"}; assert get(doc(), "python_parts")["status"] == "missing" and get(doc(), "python_parts")["how"]["kind"] == "auto"
    fx.wheelhouse = False; assert get(doc(), "python_parts")["how"]["kind"] == "command"       # no local copies: the installer command is shown instead, and nothing is offered as auto
    assert not get(doc(), "python_parts")["can_install"]
    fx.specs -= {"numpy"}; assert get(doc(), "python_sync")["status"] == "missing"
    fx.specs -= {"aaf2"}; assert get(doc(), "python_aaf")["status"] == "missing"
    # ffmpeg missing / damaged
    os.rename(fx.vend / "ffprobe", fx.vend / "gone"); assert get(doc(), "ffmpeg")["status"] == "missing" and get(doc(), "ffmpeg")["how"]["kind"] == "auto"
    os.rename(fx.vend / "gone", fx.vend / "ffprobe"); (fx.vend / "ffmpeg").write_bytes(b"tampered"); fr._sha_memo.clear()
    assert get(doc(), "ffmpeg")["status"] == "broken"
    # decoders
    p = fx.dec / decoders.REDLINE_REL; p.write_bytes(b"other"); fr._sha_memo.clear(); decoders._sha_cache.clear()
    monkeypatch.setattr(decoders, "REDLINE_CANDIDATES", []); monkeypatch.setattr(decoders, "ARTCMD_CANDIDATES", [])
    assert get(doc(), "redline")["status"] == "broken"
    os.rename(p, str(p) + ".x"); assert get(doc(), "redline")["status"] == "missing" and get(doc(), "redline")["how"]["kind"] == "auto"
    os.rename(fx.dec / decoders.ARTCMD_REL, str(fx.dec / decoders.ARTCMD_REL) + ".x"); assert get(doc(), "art_cmd")["status"] == "missing"
    # rosetta (Apple Silicon only), and RED is "broken" while Rosetta is missing
    os.rename(str(str(fx.dec / decoders.REDLINE_REL) + ".x"), fx.dec / decoders.REDLINE_REL); (fx.dec / decoders.REDLINE_REL).write_bytes(b"tool-" + decoders.REDLINE_REL.encode()); decoders._sha_cache.clear()
    fx.present.discard("/Library/Apple/usr/share/rosetta/rosetta")
    d = doc(); assert get(d, "rosetta")["status"] == "missing" and get(d, "rosetta")["how"]["command"] == "softwareupdate --install-rosetta --agree-to-license"
    assert get(d, "redline")["status"] == "broken" and fr.gate("r3d")["dep"] == "rosetta"
    fx.arch = "x86_64"; assert get(doc(), "rosetta")["status"] == "ok"
    # command line tools, vision, braw
    fx.clt = None; d = doc(); assert get(d, "clt")["status"] == "missing" and get(d, "clt")["how"]["command"] == "xcode-select --install"
    fx.macos = "12.6"; assert get(doc(), "apple_vision")["status"] == "outdated" and get(doc(), "apple_vision")["how"]["url"].startswith("x-apple.systempreferences:")
    monkeypatch.setattr(decoders, "braw_bin", lambda build=True: None); monkeypatch.setattr(decoders, "_sdk_include", lambda: None)
    assert get(doc(), "braw_sdk")["status"] == "broken"
    monkeypatch.setattr(decoders, "braw_lib", lambda: None); b = get(doc(), "braw_sdk"); assert b["status"] == "missing" and b["how"]["kind"] == "link" and b["how"]["url"].startswith("https://")
    # tailscale: not installed / not connected
    fx.ts = "NeedsLogin"; fr._ts_cache.update(t=0, v=None); assert get(doc(), "tailscale")["status"] == "broken"
    # full disk access: the probe file is unreadable
    def deny(p): raise PermissionError()
    monkeypatch.setattr(fr, "_read1", deny)
    assert get(doc(), "full_disk_access")["status"] == "missing"
    monkeypatch.setattr(fr, "_is_exe", lambda p: False); fr._ts_cache.update(t=0, v=None)
    assert get(doc(), "tailscale")["status"] == "missing"


def test_setup_needed_follows_required_items_only(fx):
    fr.mark_done()
    assert not fr.needed()
    fx.specs -= {"numpy"}; fr.invalidate(); assert not fr.needed()                    # an optional item missing does not bring the screen back
    fx.specs -= {"xxhash"}; fr.invalidate(); assert fr.needed()                         # a required one does
    fx.specs.add("xxhash"); fr.invalidate(); assert not fr.needed()


def test_slate_ai_providers_use_the_slate_sides_names(fx):
    """Integration: provider ids and Keychain accounts are the slate side's (claude | gemini | openai | local); the ChatGPT tool is the `codex` command."""
    from dit import slateai
    fx.present.discard(os.path.join(fx.home, ".claude", ".credentials.json"))
    d = get(doc(), "slate_ai"); assert d["status"] == "broken" and {p["id"] for p in d["providers"]} == {"claude", "gemini", "openai", "local"}       # installed, none signed in
    assert next(p for p in d["providers"] if p["id"] == "openai")["cli"] == "codex" and d["mode"] == "cli" and d["chosen"] is None
    assert d["how"]["url"] == fr.IN_APP_SLATES
    assert fr.KEYCHAIN_SERVICE == slateai.KEYCHAIN_SERVICE and set(fr.KEYCHAIN_ACCOUNTS) == set(slateai.PROVIDERS) - {"none"} and all(k == v for k, v in fr.KEYCHAIN_ACCOUNTS.items())
    assert fr.AI_PROVIDERS == slateai.PROVIDERS
    fx.keychain.add((fr.KEYCHAIN_SERVICE, "gemini")); assert get(doc(), "slate_ai")["status"] == "ok"                              # a Keychain key counts (account = gemini)
    fx.keychain.clear(); fx.keychain.add((fr.KEYCHAIN_SERVICE, "anthropic")); assert get(doc(), "slate_ai")["status"] == "broken"   # the old account name no longer counts
    fx.keychain.clear(); fx.present.add(os.path.join(fx.home, ".gemini", "oauth_creds.json")); assert get(doc(), "slate_ai")["status"] == "ok"
    db.set_setting("slate_ai_provider", "openai"); d = get(doc(), "slate_ai"); assert d["status"] == "broken" and d["chosen"] == "openai"      # the chosen one must be usable
    fx.no_cli = ("claude", "gemini", "codex"); d = get(doc(), "slate_ai")
    assert d["status"] == "missing" and d["how"]["kind"] == "link" and "openai/codex" in d["how"]["url"]
    db.set_setting("slate_ai_provider", "none"); d = get(doc(), "slate_ai"); assert d["how"]["url"].startswith("https://") and not d["required"] and d["status"] == "missing"


def test_slate_ai_follows_provider_and_mode(fx):
    claude_login = os.path.join(fx.home, ".claude", ".credentials.json")
    db.set_setting("slate_ai_provider", "claude"); db.set_setting("slate_ai_mode", "cli")
    d = get(doc(), "slate_ai"); assert d["status"] == "ok" and d["chosen"] == "claude" and d["mode"] == "cli"                      # signed in command line tool
    fx.present.discard(claude_login); assert get(doc(), "slate_ai")["status"] == "broken"                                       # installed, not signed in
    db.set_setting("slate_ai_mode", "api_key"); d = get(doc(), "slate_ai"); assert d["status"] == "missing" and "Keychain" in d["how"]["note"]    # api_key mode needs the key, a CLI does not help
    fx.keychain.add((fr.KEYCHAIN_SERVICE, "claude")); assert get(doc(), "slate_ai")["status"] == "ok"
    db.set_setting("slate_ai_provider", "local"); db.set_setting("slate_ai_mode", "cli"); assert get(doc(), "slate_ai")["status"] == "ok"          # a local server needs an address (the default is set), no tool
    db.set_setting("slate_ai_base_url", ""); assert get(doc(), "slate_ai")["status"] == "missing"
    db.set_setting("slate_ai_provider", "off"); assert get(doc(), "slate_ai")["chosen"] is None                                  # an old/foreign value is treated as none, never an error
    assert "off" not in (fr.AI_PROVIDERS)


def test_claude_signed_in_is_asked_of_the_tool_not_read_from_a_leftover_file(fx, monkeypatch):
    orig = fr._cmd
    def cmd(argv, timeout=5):
        if argv and argv[0].endswith("claude") and argv[1:] == ["auth", "status"]:
            return 1, json.dumps({"loggedIn": False, "authMethod": "none"})
        return orig(argv, timeout)
    monkeypatch.setattr(fr, "_cmd", cmd)                                              # the credentials file is still there (the fixture has it) but the tool says: logged out
    db.set_setting("slate_ai_provider", "claude"); db.set_setting("slate_ai_mode", "cli")
    d = get(doc(), "slate_ai"); assert d["status"] == "broken" and "not signed in" in d["how"]["note"]
    monkeypatch.setattr(fr, "_cmd", lambda argv, timeout=5: (0, json.dumps({"loggedIn": True})) if argv[1:] == ["auth", "status"] else orig(argv, timeout))
    assert get(doc(), "slate_ai")["status"] == "ok"


def test_gates_slate_agents_and_group_sync(fx):
    g = fr.gates(); assert "slate_agents" in g and "group_sync" in g and g["slate_agents"] is None and g["group_sync"] is None
    fx.present.discard(os.path.join(fx.home, ".claude", ".credentials.json")); fx.present.discard(os.path.join(fx.home, ".gemini", "oauth_creds.json")); fx.present.discard(os.path.join(fx.home, ".codex", "auth.json"))
    x = fr.gate("slate_agents"); assert x and x["dep"] == "slate_ai" and x["feature"] == "slate_agents" and x["error"] == "needs_tool" and x["how"]["url"] == fr.IN_APP_SLATES
    fx.ts = None; fr._ts_cache.update(t=0, v=None)
    x = fr.gate("group_sync"); assert x and x["dep"] == "tailscale" and x["feature"] == "group_sync" and x["status"] == "missing"
    fx.ts = "NeedsLogin"; fr._ts_cache.update(t=0, v=None); x = fr.gate("group_sync"); assert x and x["status"] == "broken"
    fx.ts = "Running"; fr._ts_cache.update(t=0, v=None); assert fr.gate("group_sync") is None


def test_continue_anyway_is_remembered_on_the_server(fx, monkeypatch):
    """The 'Continue anyway' click (POST /api/setup/done with a required item missing) leaves a marker: /api/state.setup_needed stays quiet for exactly those items."""
    from dit import api
    hub = types.SimpleNamespace(active_project=lambda: None, vols={}, keep=types.SimpleNamespace(active=False), last_wake=None, live=True, pending_drives=lambda: [], system_ignored=lambda: [])
    monkeypatch.setattr(api, "fmt_free", lambda: {}); monkeypatch.setattr(api.notify, "status", lambda: {}); monkeypatch.setattr(api.node, "configured", lambda: False)
    monkeypatch.setattr(api.repl, "link_info", lambda h: {})
    fx.specs -= {"reportlab"}; fr.invalidate()
    assert api.state(hub)["setup_needed"] is True                                    # a new Mac with a required item missing
    r = fr.mark_done()
    assert r["skipped"] is True and r["required_missing"] == ["python_parts"] and r["quiet"] is True
    assert fr.marker()["skipped"]["items"] == ["python_parts"] and fr.skipped_items() == ["python_parts"]
    fr.invalidate(); assert api.state(hub)["setup_needed"] is False and fr.needed() is False       # quiet afterwards
    d = fr.deps_doc(refresh=True); assert d["setup_needed"] is True and d["skipped"] == ["python_parts"] and d["quiet"] is True    # the check page still tells the truth
    fx.specs -= {"xxhash"}; fr.invalidate(); assert fr.needed() is False            # still the same item (python_parts): still quiet
    os.rename(fx.vend / "ffprobe", fx.vend / "gone")                                 # a DIFFERENT required item going missing brings the screen back
    fr.invalidate(); assert fr.needed() is True and api.state(hub)["setup_needed"] is True
    audit_tail = [a for a in __import__("dit.audit", fromlist=["tail"]).tail(10) if a["a"] == "setup_done"]; assert audit_tail and audit_tail[-1].get("continued_anyway") is True


def test_done_with_nothing_missing_is_not_a_skip(fx):
    r = fr.mark_done(); assert r["skipped"] is False and fr.skipped_items() == [] and "skipped" not in fr.marker()


def test_state_carries_the_slate_ai_names(fx, monkeypatch):
    from dit import api, slateai
    monkeypatch.setattr(slateai, "KEYSTORE", {"claude": "sk-ant-x"})
    hub = types.SimpleNamespace(active_project=lambda: None, vols={}, keep=types.SimpleNamespace(active=False), last_wake=None, live=True, pending_drives=lambda: [], system_ignored=lambda: [])
    monkeypatch.setattr(api, "fmt_free", lambda: {}); monkeypatch.setattr(api.notify, "status", lambda: {}); monkeypatch.setattr(api.node, "configured", lambda: False)
    monkeypatch.setattr(api.repl, "link_info", lambda h: {})
    db.set_setting("slate_ai_provider", "claude"); db.set_setting("slate_ai_mode", "cli"); db.set_setting("slate_ai_model", "sonnet")
    s = api.state(hub)
    assert s["slate_ai_model"] == "sonnet" and s["slate_ai_provider"] == "claude" and s["slate_ai_mode"] == "cli"
    assert s["slate_ai_key_set"] == {"claude": True, "gemini": False, "openai": False, "local": False} and s["settings"]["slate_ai_key_set"] == s["slate_ai_key_set"]
    assert s["settings"]["slate_ai_model"] == "sonnet" and "sk-ant-x" not in json.dumps(s)                     # existence only, never the key


def test_nothing_assumes_the_studio(fx):
    src = open(fr.__file__).read()
    for bad in ("STUDIO-SYS", "private-config", "agent-hub", "/Volumes/", "STUDIO-SYS-01", "The maintainer", "@gmail"):
        assert bad.lower() not in src.lower().replace("2t5 dit+", ""), bad


def test_marker_is_per_mac_and_sync_cannot_mark_it(fx, monkeypatch):
    assert fr.first_run() and doc()["setup_needed"]
    # rows that sync in from the other Mac (a finished job of another slot) do not make this Mac "done" and are no permission evidence
    from dit import node
    monkeypatch.setattr(node, "slot", lambda: 0); monkeypatch.setattr(node, "slot_of", lambda i: 1)
    pid = db.run("INSERT INTO project(name,client,created) VALUES('P','C',?)", (db.now(),))
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,1,'2026-11-07')", (pid,))
    db.run("INSERT INTO job(project_id,day_id,state,created,source_name) VALUES(?,?,'done',?,?)", (pid, did, db.now(), "FROM_OTHER_MAC"))
    assert get(doc(), "removable_volumes")["status"] == "unknown" and fr.first_run()
    r = fr.mark_done(); assert r["ok"] and not fr.first_run() and r["setup_needed"] is False
    rec = json.load(open(os.path.join(config.STATE_DIR, "setup.json"))); assert rec["mac_id"] == "MAC-A" and "optional_skipped" in rec
    # the very same file copied to another Mac (backup, migration) does not count there
    monkeypatch.setenv("DIT_MAC_ID", "MAC-B"); assert fr.first_run() and fr.needed()
    monkeypatch.setenv("DIT_MAC_ID", "MAC-A"); assert not fr.first_run()
    # this Mac's own finished copy is evidence for the card permission
    monkeypatch.setattr(node, "slot_of", lambda i: 0); fr.invalidate(); assert get(doc(), "removable_volumes")["status"] == "ok"


def test_mark_done_with_a_required_item_missing_keeps_setup_needed(fx):
    fx.specs -= {"reportlab"}
    r = fr.mark_done(); assert r["required_missing"] == ["python_parts"] and r["setup_needed"] is True and not fr.first_run()


def test_state_carries_setup_needed(fx, monkeypatch):
    from dit import api
    hub = types.SimpleNamespace(active_project=lambda: None, vols={}, keep=types.SimpleNamespace(active=False), last_wake=None, live=True, pending_drives=lambda: [], system_ignored=lambda: [])
    monkeypatch.setattr(api, "fmt_free", lambda: {}); monkeypatch.setattr(api.notify, "status", lambda: {}); monkeypatch.setattr(api.node, "configured", lambda: False)
    monkeypatch.setattr(api.repl, "link_info", lambda h: {})
    assert api.state(hub)["setup_needed"] is True
    fr.mark_done(); fr.invalidate(); assert api.state(hub)["setup_needed"] is False


# ---------------------------------------------------------------------------------------------------------------- HTTP + auto install with a fake download
@pytest.fixture
def http(fx):
    srv = server.serve("127.0.0.1", 0, server.Handler)
    port = srv.server_address[1]

    def call(method, path, body=None):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body or {}).encode() if method == "POST" else None, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=30) as x:
                return x.status, json.loads(x.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    yield call
    srv.shutdown()


def wk(monkeypatch):
    monkeypatch.setattr(power, "FAKE", {"pct": 90, "ac": True, "charging": False, "has_battery": True}); power._cache["v"] = None
    return dailies.Worker(types.SimpleNamespace(running={}))


def test_http_routes_and_non_auto_items_are_refused(http, fx):
    s, d = http("GET", "/api/setup/deps"); assert s == 200 and d["first_run"] is True and len(d["items"]) == len(IDS)
    s, d = http("POST", "/api/setup/deps/clt/install"); assert s == 409 and d["how"]["kind"] == "command" and "xcode-select" in d["how"]["command"]       # admin-style items are never run
    s, d = http("POST", "/api/setup/deps/rosetta/install"); assert s == 409
    s, d = http("POST", "/api/setup/deps/nope/install"); assert s == 404
    s, d = http("POST", "/api/setup/deps/ffmpeg/install"); assert s == 200 and d["already"] is True          # already fine: nothing queued
    s, d = http("GET", "/api/setup/gates"); assert s == 200 and d["gates"]["r3d"] is None
    s, d = http("POST", "/api/setup/done"); assert s == 200 and d["first_run"] is False


def test_auto_install_ffmpeg_with_a_fake_download_verifies_and_is_audited(http, fx, monkeypatch):
    zips = {}
    for n, b in fx.ff.items():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z: z.writestr(n, b)
        zips[n] = buf.getvalue()
    man = json.loads((fx.vend / "MANIFEST.json").read_text())
    for n in zips: man["files"][n]["zip_sha256"] = SHA(zips[n])
    (fx.vend / "MANIFEST.json").write_text(json.dumps(man))
    os.rename(fx.vend / "ffmpeg", fx.vend / "was-here"); fr._sha_memo.clear()
    calls = []

    def fake(runner, url, dest, sha, label, lo=0, hi=1):
        calls.append(url); open(dest, "wb").write(zips[label])
        assert SHA(zips[label]) == sha                      # the pinned zip checksum reaches the downloader
        runner.progress.update(pct=hi, phase="Downloading %s" % label)
        return dest
    monkeypatch.setattr(fr, "_download", fake)
    w = wk(monkeypatch)
    s, d = http("POST", "/api/setup/deps/ffmpeg/install"); assert s == 200 and d["job_id"] and d["job"]["kind"] == "setup"
    s2, d2 = http("POST", "/api/setup/deps/ffmpeg/install"); assert d2["job_id"] == d["job_id"] and d2["already_queued"]       # one job per item
    assert drain(w) == 1
    j = dailies.job_view(d["job_id"]); assert j["state"] == "done" and j["clips"][0]["state"] == "done"
    assert calls == ["http://x/ffmpeg.zip"]                 # only the missing one was fetched
    assert get(doc(), "ffmpeg")["status"] == "ok" and os.access(fx.vend / "ffmpeg", os.X_OK)
    acts = [a["a"] for a in audit.tail(20)]; assert "setup_install_start" in acts and "setup_install_done" in acts
    s, q = http("GET", "/api/queue?all=1&clips=0"); assert any(x["kind"] == "setup" for x in q["jobs"])                # progress is visible in the queue


def test_auto_install_refuses_a_download_with_the_wrong_checksum(http, fx, monkeypatch):
    os.rename(fx.vend / "ffmpeg", fx.vend / "was-here"); fr._sha_memo.clear()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z: z.writestr("ffmpeg", b"EVIL")
    man = json.loads((fx.vend / "MANIFEST.json").read_text()); man["files"]["ffmpeg"]["zip_sha256"] = SHA(buf.getvalue()); (fx.vend / "MANIFEST.json").write_text(json.dumps(man))
    monkeypatch.setattr(fr, "_download", lambda runner, url, dest, sha, label, lo=0, hi=1: open(dest, "wb").write(buf.getvalue()) and dest or dest)
    w = wk(monkeypatch)
    s, d = http("POST", "/api/setup/deps/ffmpeg/install")
    drain(w)
    j = dailies.job_view(d["job_id"]); assert j["state"] == "failed" and "checksum" in j["clips"][0]["reason"]
    assert not (fx.vend / "ffmpeg").exists() and get(doc(), "ffmpeg")["status"] == "missing"                        # nothing unverified was put in place
    assert "setup_install_failed" in [a["a"] for a in audit.tail(10)]


def test_download_checks_the_checksum_and_reports_no_internet(fx, monkeypatch, tmp_path):
    body = b"x" * 3000
    class R(io.BytesIO):
        headers = {"Content-Length": str(len(body))}
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: R(body))
    run = types.SimpleNamespace(stop_ev=__import__("threading").Event(), progress={})
    assert fr._download(run, "http://x", str(tmp_path / "f"), SHA(body), "t") == str(tmp_path / "f") and run.progress["pct"] == 1.0
    with pytest.raises(fr.SetupError, match="checksum"): fr._download(run, "http://x", str(tmp_path / "g"), "0" * 64, "t")
    def boom(req, timeout=0): raise urllib.error.URLError("offline")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(fr.SetupError, match="internet"): fr._download(run, "http://x", str(tmp_path / "h"), "0", "t")


def test_stop_ends_an_install_and_nothing_is_changed(fx, monkeypatch):
    fx.specs -= {"numpy"}
    pid = fr.queue_install("python_sync")[1]["job_id"]
    w = wk(monkeypatch)
    def slow(runner, argv, label, env=None):
        dailies.op(pid, "stop"); runner.stop()
        raise dailies.Stopped()
    monkeypatch.setattr(fr, "_exec", slow)
    drain(w)
    assert dailies.job_view(pid)["state"] == "stopped" and get(doc(), "python_sync")["status"] == "missing"


def test_wheel_install_runs_pip_from_the_local_copies_only(fx, monkeypatch):
    fx.specs -= {"numpy"}; seen = []
    def run(runner, argv, label, env=None): seen.append(argv); fx.specs.add("numpy"); return ""
    monkeypatch.setattr(fr, "_exec", run)
    s, d = fr.queue_install("python_sync"); w = wk(monkeypatch); drain(w)
    a = seen[0]; assert "--no-index" in a and "--find-links" in a and a[a.index("--find-links") + 1] == "/wh" and any(x.startswith("numpy==") for x in a)
    assert dailies.job_view(d["job_id"])["state"] == "done"


def test_red_install_needs_the_command_line_tools_first(fx, monkeypatch):
    os.rename(fx.dec / decoders.REDLINE_REL, str(fx.dec / decoders.REDLINE_REL) + ".x"); monkeypatch.setattr(decoders, "REDLINE_CANDIDATES", []); fx.clt = None
    s, d = fr.queue_install("redline"); w = wk(monkeypatch); drain(w)
    j = dailies.job_view(d["job_id"]); assert j["state"] == "failed" and "Command Line Tools" in j["clips"][0]["reason"]


def test_no_sudo_anywhere():
    src = open(fr.__file__).read()
    assert "sudo" not in src.replace("Never runs sudo", "").replace("no sudo", "").lower().replace("nothing runs with sudo.", "")


# ---------------------------------------------------------------------------------------------------------------- feature gating and the re-check
def test_gate_names_the_missing_item_so_the_ui_can_say_needs_redline_install(fx, monkeypatch):
    assert fr.gate("r3d") is None
    os.rename(fx.dec / decoders.REDLINE_REL, str(fx.dec / decoders.REDLINE_REL) + ".x"); monkeypatch.setattr(decoders, "REDLINE_CANDIDATES", [])
    g = fr.gate("r3d")                                      # no refresh asked: the gate looks again at just this item, so something that went missing later shows at once
    assert g["error"] == "needs_decoder" and g["dep"] == "redline" and g["name"].startswith("RED decoder") and g["how"]["kind"] == "auto" and g["can_install"] and g["required"] is False
    fx.specs -= {"aaf2"}; g = fr.gate("aaf_export"); assert g["error"] == "needs_tool" and g["dep"] == "python_aaf"
    assert fr.gate("arri") is None


def test_gate_flips_the_cached_list_and_a_required_item_brings_the_screen_back(fx):
    fr.mark_done(); doc(); assert not fr.needed()
    os.rename(fx.vend / "ffmpeg", fx.vend / "gone"); fr._sha_memo.clear()
    assert fr.gate("video_tools")["required"] is True                  # using a feature that needs it notices
    assert fr.needed()                                                  # ... and the cache was dropped, so setup_needed follows


def test_player_and_decoder_endpoints_carry_the_dep(http, fx, monkeypatch):
    os.rename(fx.dec / decoders.ARTCMD_REL, str(fx.dec / decoders.ARTCMD_REL) + ".x"); monkeypatch.setattr(decoders, "ARTCMD_CANDIDATES", [])
    s, d = http("GET", "/api/decoders"); assert d["decoders"]["arri"]["needs"]["dep"] == "art_cmd" and d["decoders"]["r3d"]["needs"] is None


# ---------------------------------------------------------------------------------------------------------------- the generated page
def test_dependencies_md_is_generated_from_the_code_and_is_current(fx):
    p = os.path.join(fr.APP, "docs", "dependencies.md")
    md = fr.render_dependencies_md()
    assert open(p).read() == md, "docs/dependencies.md is out of date: run  python3 -m dit.firstrun docs"
    for i in fr.catalog(): assert i["name"] in md
    assert md.count("| Required |") == 4
