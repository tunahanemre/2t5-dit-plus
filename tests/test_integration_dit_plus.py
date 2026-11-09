"""2T5 DIT+ integration (2026-11-08): the contracts BETWEEN the finished branches (slate agents, first run, drive ask-once, branding, Finder open).
Each test pins one seam that was a known mismatch when the branches were merged."""
import json, os, re, types
import pytest
from helpers_lite import lite  # noqa: F401
from test_slate_agents import world, srv, clip, cid, call, seed  # noqa: F401  (fixtures)
from test_first_run import fx, http, wk, doc, get  # noqa: F401  (fixtures)
from dit import config, db, dailies, firstrun as fr, slateai as AI, api, audit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    return open(os.path.join(ROOT, rel), encoding="utf-8").read()


# ---------------------------------------------------------------------------------------------------------------- 1-2: names
def test_one_set_of_provider_names_and_keychain_accounts():
    assert AI.PROVIDERS == fr.AI_PROVIDERS == ("none", "claude", "gemini", "openai", "local") and AI.MODES == ("cli", "api_key")
    assert fr.KEYCHAIN_SERVICE == AI.KEYCHAIN_SERVICE == "2T5 DIT+ slate AI"
    assert fr.KEYCHAIN_ACCOUNTS == {"claude": "claude", "gemini": "gemini", "openai": "openai", "local": "local"}
    assert AI.CLI_NAME["openai"] == "codex"                                           # openai uses the codex CLI
    src = _read("dit/firstrun.py")
    assert '"anthropic"' not in src and "account = anthropic" not in src
    assert '"off"' not in src and "'off'" not in src                                  # the first run no longer has its own "mode off"
    ui = _read("ui/slate-ai.js")
    assert "codex" not in ui.replace("openai -> codex", "")                           # the page uses the setting's names; the tool name comes from the server (`cli`)


# ---------------------------------------------------------------------------------------------------------------- 3: routes
def test_the_pages_routes_are_real_and_the_old_ones_still_work(srv, monkeypatch):
    l, pa, pb = srv
    store = {}
    monkeypatch.setattr(AI, "KEYSTORE", store)
    for base in ("/api/slates/ai", "/api/slate-ai"):
        s, d = call(pa, "POST", base + "/key", {"provider": "claude", "key": "fake-key-api03-SECRETSECRET1234"})
        assert s == 200 and d["ok"] and d["key_saved"] is True and d["key_set"]["claude"] is True and "SECRET" not in json.dumps(d)
        assert store["claude"].startswith("sk-ant")
        s, d = call(pa, "POST", base + "/key", {"provider": "claude", "key": ""})
        assert s == 200 and d["key_saved"] is False and "claude" not in store
    s, d = call(pa, "POST", "/api/slates/ai/key", {"provider": "nope", "key": "abc"}); assert s == 400
    s, d = call(pa, "POST", "/api/slates/ai/key", {"provider": "claude", "key": "has a space"}); assert s == 400 and "key" in d["error"]
    # "Test with a sample slate" under both names; the answer carries what the page prints
    db.set_setting("slate_ai_provider", "none")
    for base in ("/api/slates/ai", "/api/slate-ai"):
        s, d = call(pa, "POST", base + "/test", {})
        assert s == 200 and d["ok"] is False and d["error"] and d["note"] == d["error"] and d["fields"] == {} and "confidence" in d


def test_keys_and_tests_are_this_macs_owner_only(srv, monkeypatch):
    l, pa, pb = srv                                                                     # pa = loopback, pb = the read-only (tailnet) listener
    monkeypatch.setattr(AI, "KEYSTORE", {})
    for p in ("/api/slates/ai/key", "/api/slate-ai/key", "/api/slates/ai/test", "/api/slate-ai/test"):
        s, d = call(pb, "POST", p, {"provider": "claude", "key": "sk-x-1234567890"})
        assert s in (401, 403), (p, s)
    assert AI.KEYSTORE == {}


def test_the_sample_test_returns_fields_for_the_page(world, monkeypatch):
    monkeypatch.setattr(AI, "KEYSTORE", {})
    monkeypatch.setenv("DIT_CLAUDE", "/bin/echo")
    monkeypatch.setenv("DIT_SLATE_AGENT_SCRATCH", os.path.join(world.root, "scratch"))
    db.set_setting("slate_ai_provider", "claude"); db.set_setting("slate_ai_mode", "cli")
    good = {"board_visible": True, "scene": {"value": "12A", "certainty": "clear", "why": "box"}, "shot": {"value": "3", "certainty": "clear", "why": "box"}, "take": {"value": "4", "certainty": "clear", "why": "box"}}
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: json.dumps({"result": json.dumps(good)}))
    r = AI.test_sample()
    assert r["ok"] and r["fields"] == {"scene": "12A", "shot": "3", "take": "4"} and r["note"] == "" and r["confidence"] is None
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: json.dumps({"result": json.dumps({**good, "take": {"value": "9", "certainty": "clear", "why": "box"}})}))
    r = AI.test_sample(); assert not r["ok"] and r["fields"]["take"] == "9" and "2 of 3" in r["note"]


def test_state_over_http_has_the_model_and_the_key_flags(srv, monkeypatch):
    l, pa, pb = srv
    monkeypatch.setattr(AI, "KEYSTORE", {"gemini": "k-123456789"})
    db.set_setting("slate_ai_model", "gemini-2.5-flash")
    import server
    server.HUB = types.SimpleNamespace(live=True, running={}, vols={}, keep=types.SimpleNamespace(active=False), last_wake=None, active_project=lambda: None, pending_drives=lambda: [], system_ignored=lambda: [])
    s, d = call(pa, "GET", "/api/state")
    assert s == 200 and d["slate_ai_model"] == "gemini-2.5-flash" and d["slate_ai_key_set"]["gemini"] is True and d["settings"]["slate_ai_key_set"]["claude"] is False
    assert d["settings"]["slate_ai_provider"] == "none" and d["settings"]["slate_ai_mode"] == "cli" and "k-123456789" not in json.dumps(d)
    assert "pending_drives" in d and d["drives_pending"] == 0                         # ask-once: both the list and the count are on the state (the page reads the count)


# ---------------------------------------------------------------------------------------------------------------- 4: first run
def test_stop_resume_cancel_of_a_setup_job_through_the_queue_routes(http, fx):
    os.rename(fx.vend / "ffmpeg", fx.vend / "was-here"); fr._sha_memo.clear()
    s, d = http("POST", "/api/setup/deps/ffmpeg/install"); assert s == 200 and d["job"]["kind"] == "setup"
    jid = d["job_id"]
    st = lambda: dailies.job_view(jid)["state"]
    assert st() == "queued"
    s, _ = http("POST", "/api/queue/%d/stop" % jid); assert s == 200 and st() == "stopped"
    s, g = http("GET", "/api/setup/deps?refresh=1"); inst = next(i for i in g["items"] if i["id"] == "ffmpeg")["install"]
    assert inst["job_id"] == jid and inst["state"] == "stopped"                         # the screen shows 'Stopped' and offers Resume
    s, _ = http("POST", "/api/queue/%d/resume" % jid); assert s == 200 and st() == "queued"
    s, g = http("GET", "/api/setup/deps"); assert next(i for i in g["items"] if i["id"] == "ffmpeg")["install"]["state"] == "queued"
    s, _ = http("POST", "/api/queue/%d/cancel" % jid); assert s == 200 and st() == "cancelled"
    s, d2 = http("POST", "/api/setup/deps/ffmpeg/install"); assert d2["job_id"] != jid                         # after a cancel the item can be started again


def test_continue_anyway_over_http_and_gates_over_http(http, fx):
    fx.specs -= {"reportlab"}; fr.invalidate()
    s, g = http("GET", "/api/setup/gates"); assert s == 200 and {"slate_agents", "group_sync"} <= set(g["gates"])
    s, d = http("POST", "/api/setup/done"); assert s == 200 and d["skipped"] is True and d["required_missing"] == ["python_parts"]
    s, d = http("GET", "/api/setup/deps"); assert d["first_run"] is False and d["skipped"] == ["python_parts"] and d["quiet"] is True


# ---------------------------------------------------------------------------------------------------------------- 5: ask-once on the page's side
def test_the_drive_page_reads_what_the_server_sends():
    js = _read("ui/drives.js")
    assert "drives_pending" in js and "/api/drives/pending" in js and "/api/drives/known" in js and "'/choose'" in js.replace('"', "'")
    assert "Array.isArray(j) ? j : j.drives" in js                                    # both a bare list and {drives: [...]}
    srv_src = _read("server.py")
    assert 'def _dpend' in srv_src and 'def _dknown' in srv_src and "/choose" in srv_src and "HUB.choose_drive" in srv_src
    st = _read("dit/api.py"); assert '"pending_drives": hub.pending_drives()' in st and '"drives_pending": len(hub.pending_drives())' in st


# ---------------------------------------------------------------------------------------------------------------- 6-7: one name, one header
VISIBLE = ["ui/index.html", "ui/brand.js", "ui/brand.css", "app/main.go", "app/player/main.go", "dit/notify.py", "dit/reports.py", "dit/reports2.py", "dit/reports3.py", "dit/brand.py",
           "dit/mhl.py", "dit/firstrun.py", "dit/choice.py", "dit/slateai.py", "dit/slateagent.py", "launcher/2T5 DIT.app/Contents/Info.plist", "scripts/build-player.sh"]


def test_the_product_name_is_2T5_DIT_PLUS_everywhere_a_person_sees_it():
    bad = []
    for rel in VISIBLE:
        if not os.path.exists(os.path.join(ROOT, rel)):
            continue
        for n, line in enumerate(_read(rel).splitlines(), 1):
            for m in re.finditer(r"2T5[ -]DIT(?![+A-Za-z-])", line):
                if rel.endswith(".py") and line.lstrip().startswith("#"):
                    continue
                if re.search(r"2T5 DIT\.app|2T5-DIT/|Logs/2T5-DIT|2T5-DIT\b(?!\+)", line) and not re.search(r"2T5 DIT(?!\+)(?!\.app)", line):
                    continue                                                           # internal ids: the app bundle file name, log/data folders
                bad.append((rel, n, line.strip()[:90]))
    assert not bad, bad
    import server
    assert server.Handler.server_version.startswith("2T5-DIT+/")
    assert 'NAME = "2T5 DIT+"' in _read("dit/firstrun.py")
    assert '"2T5 DIT+"' in _read("dit/mhl.py")                                        # the ASC MHL creator tool
    main = _read("app/main.go"); assert 'Title:     "2T5 DIT+"' in main and 'mac.AboutInfo{Title: "2T5 DIT+"' in main
    pl = _read("app/player/main.go"); assert '"2T5 DIT+ Player"' in pl


def test_the_header_has_one_brand_element_and_no_leftover_title():
    h = _read("ui/index.html")
    assert h.count('id="brand"') == 1 and h.count('<header class="top">') == 1
    assert h.count("/brand.css") == 1 and h.count("/brand.js") == 1 and h.count("/ready.css") == 1 and h.count("/drives.css") == 1
    assert h.count('/drives.js') == 1 and h.count('/ready.js') == 1 and h.count('/slate-ai.js') == 1
    top = h[h.index('<header class="top">'):h.index("</header>")]
    assert 'class="mk"' in top and top.count('<span class="b-txt">DIT+</span>') == 1 and top.count('class="mk"') == 1      # the 2T5 mark and the word "DIT+", once each
    assert len(re.findall(r'<script[^>]+src="/(?:[a-z0-9-]+)\.js"', h)) == len(set(re.findall(r'<script[^>]+src="(/[a-z0-9-]+\.js)"', h)))      # no script twice
