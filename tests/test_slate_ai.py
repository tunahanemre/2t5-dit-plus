"""The AI the user chose reads unreadable slates (dit/slateai.py): provider settings, Keychain-only keys, the CLI and API adapters (all mocked: no paid call, no real CLI), the common strict answer
format and the identical clear / unsure / never-overwrite rules, the privacy hint, "test with a sample slate", and that no secret reaches a log or an answer."""
import json, os, re, stat
import pytest
from helpers_lite import jpeg, lite  # noqa: F401
from test_slate_agents import world, srv, clip, cid, meta_of, users, call, seed, tech      # noqa: F401  (fixtures)
from dit import config, db, slateagent as A, slateai as AI

KEY = "fake-test-SECRETSECRETSECRET1234567890"


@pytest.fixture
def ai(world, monkeypatch):
    store = {}
    monkeypatch.setattr(AI, "KEYSTORE", store)
    monkeypatch.setattr(AI, "HTTP", None)
    monkeypatch.setattr(AI, "RUN_CLI", None)
    monkeypatch.setenv("DIT_SLATE_AGENT_SCRATCH", os.path.join(world.root, "scratch"))
    for k in ("DIT_CLAUDE", "DIT_GEMINI", "DIT_CODEX"):
        monkeypatch.setenv(k, "/bin/echo")                                                          # "the CLI exists"
    tdir = config.path("thumbs", str(world.jid)); os.makedirs(tdir, exist_ok=True)
    jpeg(os.path.join(tdir, "s.jpg"))
    db.run("UPDATE clip SET meta_json=json_set(meta_json,'$.slate_read.thumb','s.jpg') WHERE rel!='A001C003.mov'")
    world.store = store
    return world


def choose(provider, mode="cli", model=""):
    db.set_setting("slate_ai_provider", provider); db.set_setting("slate_ai_mode", mode); db.set_setting("slate_ai_model", model)


ANSWER = {"board_visible": True, "scene": {"value": "12a", "certainty": "clear", "why": "top left box"}, "shot": {"value": "3", "certainty": "unsure", "why": "3 or 8"},
          "take": {"value": "", "certainty": "none", "why": "blank"}, "roll": {"value": "", "certainty": "none", "why": ""}, "camera": {"value": "", "certainty": "none", "why": ""}, "note": ""}


# ---------------------------------------------------------------------------------------------------------------- settings, privacy hint, readiness
def test_a_fresh_mac_sends_nothing_anywhere(ai):
    c = AI.cfg()
    assert c["provider"] == "none" and c["mode"] == "cli" and "Nowhere" in AI.sends_to(c)
    assert AI.ready(c)[0] is False and A.can_run()[0] is False
    r = AI.run_once()
    assert r["ok"] is False and "no AI provider" in r["why"]


@pytest.mark.parametrize("provider,mode,word", [("claude", "cli", "Anthropic"), ("claude", "api_key", "Anthropic"), ("gemini", "cli", "Google"), ("gemini", "api_key", "Google"),
                                                 ("openai", "cli", "OpenAI"), ("openai", "api_key", "OpenAI")])
def test_the_hint_says_which_service_the_frame_goes_to(ai, provider, mode, word):
    choose(provider, mode)
    t = AI.sends_to()
    assert word in t and "no project, client or file names" in t and ("command line tool" in t if mode == "cli" else "API key" in t)
    choose("local", "api_key"); db.set_setting("slate_ai_base_url", "http://127.0.0.1:11434/v1")
    assert "127.0.0.1:11434" in AI.sends_to()


def test_ready_needs_the_cli_or_the_key(ai, monkeypatch):
    choose("gemini", "cli")
    assert AI.ready()[0]
    monkeypatch.setenv("DIT_GEMINI", "/nonexistent/gemini"); monkeypatch.setattr(AI.shutil, "which", lambda n: None); monkeypatch.setattr(AI.os, "access", lambda p, m: False)
    assert AI.ready() == (False, "the gemini command line tool was not found on this Mac")
    monkeypatch.undo()
    choose("openai", "api_key")
    monkeypatch.setattr(AI, "KEYSTORE", {})
    assert AI.ready()[0] is False and "API key" in AI.ready()[1]
    AI.key_set("openai", KEY)
    assert AI.ready()[0]


def test_keys_live_only_in_the_keychain_and_never_in_an_answer(srv, monkeypatch):
    l, pa, pb = srv
    store = {}
    monkeypatch.setattr(AI, "KEYSTORE", store)
    code, j = call(pa, "POST", "/api/slate-ai/key", {"provider": "openai", "key": KEY})
    assert code == 200 and j["key_saved"] is True and KEY not in json.dumps(j) and store == {"openai": KEY}
    assert call(pb, "POST", "/api/slate-ai/key", {"provider": "openai", "key": KEY})[0] == 403         # this Mac's own address only
    assert call(pa, "POST", "/api/slate-ai/key", {"provider": "openai", "key": "bad key with spaces"})[0] == 400
    st = call(pa, "GET", "/api/slate-ai/status")[1]
    assert KEY not in json.dumps(st) and st["providers"]["openai"]["key_saved"] is True and st["provider"] == "none"
    assert not any(KEY in str(v) for v in db.q("SELECT value FROM setting"))                         # not in the database
    assert KEY not in open(config.path("logs", "audit.jsonl")).read()                                  # nor in the audit log
    assert call(pa, "POST", "/api/slate-ai/key", {"provider": "openai", "key": ""})[0] == 200 and store == {}
    with pytest.raises(ValueError):
        AI.key_set("nobody", KEY)


def test_settings_are_validated(srv):
    l, pa, pb = srv
    for bad in ({"slate_ai_provider": "bing"}, {"slate_ai_mode": "magic"}, {"slate_ai_model": "x; rm -rf"}, {"slate_ai_base_url": "file:///etc"}):
        assert call(pa, "POST", "/api/settings", bad)[0] == 400, bad
    assert call(pa, "POST", "/api/settings", {"slate_ai_provider": "gemini", "slate_ai_mode": "api_key", "slate_ai_model": "gemini-2.5-flash"})[0] == 200
    assert AI.cfg()["provider"] == "gemini" and AI.model_of() == "gemini-2.5-flash"
    db.set_setting("slate_ai_model", "")
    assert AI.model_of() == "gemini-2.5-flash"                                                       # the default is vision capable


# ---------------------------------------------------------------------------------------------------------------- the common answer and its rules
def test_parse_both_answer_forms_and_verdict_rules():
    item = {"empty_fields": ["scene", "shot", "take"], "optional_fields": ["roll"]}
    a = AI.parse_answer("Sure! " + json.dumps(ANSWER) + " done")
    clear, unsure, note = AI.verdict(a, item)
    assert clear == {"scene": "12A"} and unsure == {"shot": "3"} and "top left box" in note
    short = AI.parse_answer('{"fields": {"scene": "7", "take": "B"}, "confidence": "clear", "note": "x"}')
    c, u, _ = AI.verdict(short, item)
    assert c == {} and u == {"scene": "7", "take": "B"}                                               # the short form carries no reason: only 'unsure'
    assert AI.parse_answer("no json at all") is None and AI.parse_answer("{broken") is None
    bad = {"scene": {"value": "19.03", "certainty": "clear", "why": "w"}, "take": {"value": "50", "certainty": "clear", "why": "w"}, "shot": {"value": "7.2", "certainty": "clear", "why": "w"},
           "roll": {"value": "A;DROP TABLE", "certainty": "clear", "why": "w"}}
    assert AI.verdict(bad, item)[:2] == ({}, {})                                                      # invalid shapes are dropped, never a fill
    assert AI.verdict({"board_visible": False, "note": "no board"}, item) == ({}, {}, "no board")
    assert AI.verdict({"scene": {"value": "1", "certainty": "clear", "why": "w"}}, {"empty_fields": ["take"]})[:2] == ({}, {})   # a field not asked for


# ---------------------------------------------------------------------------------------------------------------- CLI adapters
def capture(monkeypatch, answer=ANSWER):
    seen = []
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: seen.append((cmd, prompt, cwd)) or json.dumps({"result": json.dumps(answer)}) if "claude" in os.path.basename(cmd[0]) or True else "")
    return seen


def test_claude_cli_has_one_tool_and_files_in_its_scratch(ai, monkeypatch):
    choose("claude", "cli")
    seen = []
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: seen.append((cmd, prompt, cwd)) or json.dumps({"type": "result", "result": json.dumps(ANSWER)}))
    r = AI.run_once()
    cmd, prompt, cwd = seen[0]
    assert cmd[cmd.index("--tools") + 1] == "Read" and "--strict-mcp-config" in cmd and "Bash" not in " ".join(cmd) and "--no-session-persistence" in cmd
    assert "slate-0.jpg" in prompt and cwd == os.environ["DIT_SLATE_AGENT_SCRATCH"]
    assert "A001C001" not in prompt and "2026-11-TEST" not in prompt and "A001" not in prompt             # no clip, card or project name goes out
    res = r["results"][0]
    assert res["result"] == "filled" and users(ai, "A001C001.mov")["scene"] == {**users(ai, "A001C001.mov")["scene"], "v": "12A", "src": "agent:claude"}
    assert meta_of(ai, "A001C001.mov")["slate_suggest"]["fields"] == {"shot": "3"} and "shot" not in users(ai, "A001C001.mov")


def test_gemini_and_codex_cli_command_lines(ai, monkeypatch):
    seen = []
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: seen.append(cmd) or "```json\n" + json.dumps(ANSWER) + "\n```")
    choose("gemini", "cli"); AI.run_once(max_clips=1)
    g = seen[-1]
    assert g[1] == "-p" and "--approval-mode" in g and g[g.index("--approval-mode") + 1] == "plan" and "-m" in g and g[g.index("-m") + 1] == "gemini-2.5-flash"
    assert users(ai, "A001C001.mov")["scene"]["src"] == "agent:gemini"
    db.run("UPDATE clip SET meta_json=json_remove(meta_json,'$.user','$.slate_agent','$.slate_suggest','$.slate_claim')")
    choose("openai", "cli"); AI.run_once(max_clips=1)
    o = seen[-1]
    assert o[1] == "exec" and "--sandbox" in o and o[o.index("--sandbox") + 1] == "read-only" and "-i" in o
    assert users(ai, "A001C001.mov")["scene"]["src"] == "agent:openai"


# ---------------------------------------------------------------------------------------------------------------- API adapters (mocked HTTP: nothing is sent anywhere)
def test_api_adapters_build_the_right_requests(ai, monkeypatch):
    sent = []

    def http(url, headers, body, timeout):
        sent.append((url, headers, body))
        if "anthropic" in url: return {"content": [{"type": "text", "text": json.dumps(ANSWER)}]}
        if "generativelanguage" in url: return {"candidates": [{"content": {"parts": [{"text": json.dumps(ANSWER)}]}}]}
        return {"choices": [{"message": {"content": json.dumps(ANSWER)}}]}
    monkeypatch.setattr(AI, "HTTP", http)
    for p, mode in (("claude", "api_key"), ("gemini", "api_key"), ("openai", "api_key"), ("local", "api_key")):
        db.run("UPDATE clip SET meta_json=json_remove(meta_json,'$.user','$.slate_agent','$.slate_suggest','$.slate_claim')")
        choose(p, mode); ai.store[p] = KEY if p != "local" else ""
        db.set_setting("slate_ai_base_url", "http://127.0.0.1:11434/v1")
        AI.run_once(max_clips=1)
        url, headers, body = sent[-1]
        assert users(ai, "A001C001.mov")["scene"]["src"] == "agent:" + p, p
        assert KEY not in url and KEY not in json.dumps(body)                                           # the key only ever travels in a header
        if p == "claude":
            assert url.startswith("https://api.anthropic.com/") and headers["x-api-key"] == KEY and body["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"
        if p == "gemini":
            assert "gemini-2.5-flash:generateContent" in url and headers["x-goog-api-key"] == KEY and body["generationConfig"]["responseMimeType"] == "application/json"
        if p == "openai":
            assert url == "https://api.openai.com/v1/chat/completions" and headers["Authorization"] == "Bearer " + KEY and body["response_format"] == {"type": "json_object"}
        if p == "local":
            assert url == "http://127.0.0.1:11434/v1/chat/completions" and "Authorization" not in headers


def test_a_failing_provider_writes_nothing_logs_no_secret_and_releases_the_clip(ai, monkeypatch):
    choose("openai", "api_key"); ai.store["openai"] = KEY

    def boom(url, headers, body, timeout):
        raise RuntimeError("the service answered 401: invalid key %s" % KEY)
    monkeypatch.setattr(AI, "HTTP", boom)
    r = AI.run_once()
    assert r["results"][0]["result"] == "error" and KEY not in json.dumps(r)
    assert KEY not in open(config.path("logs", "slate-agent.log")).read()
    assert not users(ai, "A001C001.mov") and not A._claim_live(meta_of(ai, "A001C001.mov"))
    assert [x["clip_name"] for x in A.pending()] == ["A001C001.mov", "A001C002.mov"]                 # still pending for a later run
    assert "***" in AI.redact("x fake-ant-abcdefghijklmnop1234 y AIzaSyABCDEFGHIJKLMNOPQRSTUV")


# ---------------------------------------------------------------------------------------------------------------- the same rules for every provider
def test_never_overwrites_and_unwanted_fields_are_dropped_for_any_provider(ai, monkeypatch):
    slate_set = __import__("dit.slate", fromlist=["x"]).set_fields
    slate_set(ai.jid, "A001C001.mov", {"scene": "7"})                                                 # a person typed the scene
    choose("gemini", "cli")
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: json.dumps({**ANSWER, "take": {"value": "2", "certainty": "clear", "why": "lower right"}}))
    AI.run_once(max_clips=1)
    u = users(ai, "A001C001.mov")
    assert u["scene"]["v"] == "7" and "src" not in u["scene"]                                         # scene was not even asked for; the typed value stands
    assert u["take"]["v"] == "2" and u["take"]["src"] == "agent:gemini"


def test_blank_boards_are_skipped_with_the_reason_and_not_asked_again(ai, monkeypatch):
    choose("claude", "cli")
    blank = {"board_visible": True, **{f: {"value": "", "certainty": "none", "why": "blank box"} for f in ("scene", "shot", "take", "roll", "camera")}}
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: json.dumps({"result": json.dumps(blank)}))
    r = AI.run_once()
    assert [x["result"] for x in r["results"]] == ["skipped", "skipped"] and A.pending() == []
    assert meta_of(ai, "A001C001.mov")["slate_agent"]["result"] == "skipped" and not users(ai, "A001C001.mov")


def test_the_setting_switch_stops_the_run_and_one_run_at_a_time(ai, monkeypatch):
    choose("claude", "cli")
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: json.dumps({"result": json.dumps(ANSWER)}))
    db.set_setting("slate_agent_fill", False)
    assert AI.run_once()["ok"] is False
    db.set_setting("slate_agent_fill", True)
    assert AI._run_lock.acquire(False)
    try:
        assert "already going" in AI.run_once()["why"]
    finally:
        AI._run_lock.release()


# ---------------------------------------------------------------------------------------------------------------- "Test with a sample slate"
def test_sample_slate_test(ai, monkeypatch):
    choose("claude", "cli")
    good = {"board_visible": True, "scene": {"value": "12A", "certainty": "clear", "why": "box"}, "shot": {"value": "3", "certainty": "clear", "why": "box"}, "take": {"value": "4", "certainty": "clear", "why": "box"}}
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: json.dumps({"result": json.dumps(good)}))
    r = AI.test_sample()
    assert r["ok"] is True and r["matched"] == ["scene", "shot", "take"] and os.path.getsize(os.path.join(os.environ["DIT_SLATE_AGENT_SCRATCH"], "slate-sample.jpg")) > 2000
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: json.dumps({"result": json.dumps({**good, "take": {"value": "9", "certainty": "clear", "why": "box"}})}))
    r = AI.test_sample()
    assert r["ok"] is False and r["wrong"] == ["take"]
    monkeypatch.setattr(AI, "RUN_CLI", lambda cmd, prompt, cwd, timeout: (_ for _ in ()).throw(RuntimeError("claude exit 1: not logged in")))
    assert AI.test_sample()["ok"] is False
    choose("none"); assert AI.test_sample()["ok"] is False


def test_status_route_and_trigger_use_the_chosen_provider(srv, monkeypatch):
    l, pa, pb = srv
    monkeypatch.setattr(AI, "KEYSTORE", {})
    j = call(pa, "GET", "/api/slate-ai/status")[1]
    assert j["provider"] == "none" and j["ready"] is False and set(j["providers"]) == {"claude", "gemini", "openai", "local"} and "Nowhere" in j["sends_to"]
    assert {"cli_found", "cli_logged_in", "key_saved"} <= set(j["providers"]["claude"])
    assert call(pa, "POST", "/api/slate-ai/run", {})[0] == 409                                         # nothing chosen
    assert call(pa, "POST", "/api/slate-ai/test", {})[1]["ok"] is False


def test_no_delete_or_format_code_in_the_new_modules():
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dit")
    for fn in ("slateagent.py", "slateai.py"):
        src = open(os.path.join(root, fn)).read()
        src = re.sub(r'""".*?"""', "", src, flags=re.S)
        assert not re.search(r"os\.remove|os\.unlink|rmtree|os\.rmdir|shutil\.move|os\.replace|\.truncate\(", src), fn
