"""Agents fill unreadable slates (dit/slateagent.py, bin/slate-agent-run, docs/slate-agents.md): the write rules, provenance, the door rights, suggestions, undo, the
two-Mac merge, the pending list, the trigger conditions and the runner (with a fake `claude`). No disk images are attached (the light fixture only)."""
import importlib.machinery, importlib.util, json, os, stat, subprocess, sys, threading, time, urllib.error, urllib.request
import pytest
from helpers_lite import lite, seed, tech
from dit import audit, config, db, door, dual, node, power, proxy, slate, slateagent as A, slatereader as R, meta
import server

SR = {"at": "2026-11-08T10:00:00", "region": "head", "t": 3.0, "upside_down": False, "labels": ["scene", "shot", "take"], "thumb": None, "unread": True, "fields": {}, "text": "SC SHOT TAKE"}


def clip(rel, user=None, sr=True, **tech_kw):
    return {"rel": rel, "size": 1000, "tech": tech(**tech_kw), "user": user or {}, "meta": ({"slate_read": dict(SR)} if sr else {})}


def cid(l, rel):
    return proxy.clip_id(l.jid, rel)


def meta_of(l, rel):
    return json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (l.jid, rel))["meta_json"])


def users(l, rel):
    return meta_of(l, rel).get("user") or {}


@pytest.fixture
def world(lite):
    seed(lite, [clip("A001C001.mov"), clip("A001C002.mov"), clip("A001C003.mov", sr=False)])
    db.set_setting("slate_agent_fill", True)
    return lite


# ---------------------------------------------------------------------------------------------------------------- the write rules
def test_clear_fills_only_empty_fields_and_marks_the_agent(world):
    l = world
    r = A.fill(cid(l, "A001C001.mov"), {"scene": "12A", "shot": "3", "take": "4"}, "dit", "clear", "board read")
    assert r["result"] == "filled" and r["filled"] == {"scene": "12A", "shot": "3", "take": "4"}
    u = users(l, "A001C001.mov")
    assert {k: (v["v"], v["src"]) for k, v in u.items()} == {"scene": ("12A", "agent:dit"), "shot": ("3", "agent:dit"), "take": ("4", "agent:dit")}
    assert A.provenance(u["scene"]) == "agent:dit"
    assert [e["a"] for e in audit.tail(20) if e.get("a") == "slate_agent_fill"] == ["slate_agent_fill"]


def test_never_overwrites_typed_cleared_slate_or_camera_values(world):
    l = world
    seed_u = {"scene": {"v": "7", "ts": "2026-11-08T09:00:00.000Z", "by": 0},                     # typed by a person
              "shot": {"v": "", "ts": "2026-11-08T09:00:00.000Z", "by": 0},                       # typed then CLEARED by a person: hands off
              "take": {"v": "2", "ts": "2026-11-08T09:00:00.000Z", "by": 0, "src": "slate", "conf": 0.9}}
    db.run("UPDATE clip SET meta_json=json_set(meta_json,'$.user',json(?)) WHERE job_id=? AND rel=?", (json.dumps(seed_u), l.jid, "A001C001.mov"))
    r = A.fill(cid(l, "A001C001.mov"), {"scene": "9", "shot": "1", "take": "3", "roll": "A003"}, "dit", "clear")
    assert r["filled"] == {"roll": "A003"} and set(r["skipped"]) == {"scene", "shot", "take"}
    u = users(l, "A001C001.mov")
    assert u["scene"]["v"] == "7" and "src" not in u["scene"] and u["shot"]["v"] == "" and u["take"]["src"] == "slate"
    # a value the camera file itself carries is not empty either
    seed(l, [clip("B001C001.mov", scene="5")], pname="2026-11-TEST-R5")
    cb = proxy.clip_id(db.one("SELECT MAX(id) i FROM job")["i"], "B001C001.mov")
    db.run("UPDATE clip SET meta_json=json_set(meta_json,'$.technical.scene','5') WHERE rel='B001C001.mov'")
    assert A.fill(cb, {"scene": "6"}, "dit", "clear")["skipped"]["scene"].startswith("the camera file")


def test_implausible_or_repaired_values_are_rejected_not_written(world):
    l = world
    r = A.fill(cid(l, "A001C001.mov"), {"scene": "19.03", "take": "50", "shot": "7.2", "roll": "A 003 !!"}, "dit", "clear")
    assert r["filled"] == {} and set(r["rejected"]) == {"scene", "take", "shot", "roll"}
    assert users(l, "A001C001.mov") == {}
    r = A.fill(cid(l, "A001C001.mov"), {"scene": "73/74", "take": "b", "shot": "5B"}, "dit", "clear")
    assert r["filled"] == {"scene": "73/74", "take": "B", "shot": "5B"}
    with pytest.raises(A.Refused):
        A.fill(cid(l, "A001C001.mov"), {"colour": "red"}, "dit", "clear")                           # unknown field
    with pytest.raises(A.Refused):
        A.fill(cid(l, "A001C001.mov"), {}, "dit", "clear")
    with pytest.raises(A.Refused):
        A.fill(cid(l, "A001C001.mov"), {"scene": "1"}, "dit", "maybe")


def test_no_slate_on_the_clip_means_no_fill(world):
    with pytest.raises(A.Refused) as e:
        A.fill(cid(world, "A001C003.mov"), {"scene": "1"}, "dit", "clear")
    assert "no slate was found" in str(e.value)


def test_unsure_stores_a_suggestion_and_fills_nothing(world):
    l = world
    r = A.fill(cid(l, "A001C001.mov"), {"scene": "12A", "take": "4"}, "dit", "unsure", "the 4 could be a 9")
    assert r["result"] == "suggested" and r["filled"] == {} and r["suggested"] == {"scene": "12A", "take": "4"}
    m = meta_of(l, "A001C001.mov")
    assert not m.get("user") and m["slate_suggest"]["status"] == "open" and m["slate_suggest"]["agent"] == "dit"
    assert any(e.get("a") == "slate_agent_suggest" for e in audit.tail(20))
    brief = __import__("dit.api", fromlist=["x"])._slate_brief(m)
    assert brief["suggestion"]["fields"] == {"scene": "12A", "take": "4"}
    # accept: written AS TYPED (a person agreed), the source is remembered in "from"
    a = A.accept_suggestion(cid(l, "A001C001.mov"))
    assert a["filled"] == {"scene": "12A", "take": "4"}
    u = users(l, "A001C001.mov")
    assert "src" not in u["scene"] and u["scene"]["from"] == "agent:dit" and A.provenance(u["scene"]) == "typed"
    assert meta_of(l, "A001C001.mov")["slate_suggest"]["status"] == "accepted"
    with pytest.raises(A.Refused):
        A.accept_suggestion(cid(l, "A001C001.mov"))                                                  # nothing open any more


def test_accept_skips_what_a_person_typed_meanwhile_and_dismiss_keeps_it_empty(world):
    l = world
    A.fill(cid(l, "A001C001.mov"), {"scene": "12A", "take": "4"}, "dit", "unsure")
    slate.set_fields(l.jid, "A001C001.mov", {"scene": "99"})
    a = A.accept_suggestion(cid(l, "A001C001.mov"))
    assert a["filled"] == {"take": "4"} and "scene" in a["skipped"] and users(l, "A001C001.mov")["scene"]["v"] == "99"
    A.fill(cid(l, "A001C002.mov"), {"scene": "3"}, "dit", "unsure")
    assert A.dismiss_suggestion(cid(l, "A001C002.mov"))["ok"]
    assert not users(l, "A001C002.mov") and meta_of(l, "A001C002.mov")["slate_suggest"]["status"] == "dismissed"
    with pytest.raises(A.Refused):
        A.dismiss_suggestion(cid(l, "A001C002.mov"))


def test_undo_agent_clears_only_agent_fields_and_blocks_refills(world):
    l = world
    slate.set_fields(l.jid, "A001C001.mov", {"scene": "7"})
    A.fill(cid(l, "A001C001.mov"), {"shot": "3", "take": "4"}, "dit", "clear")
    r = A.undo_agent(cid(l, "A001C001.mov"))
    assert sorted(r["cleared"]) == ["shot", "take"]
    u = users(l, "A001C001.mov")
    assert u["scene"]["v"] == "7" and u["shot"]["v"] == "" and u["shot"]["src"] == "agent-undone" and slate.get(meta_of(l, "A001C001.mov"), "shot") == ""
    assert A.fill(cid(l, "A001C001.mov"), {"shot": "9"}, "dit", "clear")["skipped"]                  # an agent does not refill what a person took back
    # the slate reader does not refill it either, and may replace a live agent value
    A.fill(cid(l, "A001C002.mov"), {"scene": "5"}, "dit", "clear")
    fr = {"jpeg": b"\xff\xd8\xff\xd9", "t": 1.0, "region": "head", "upside_down": False}
    res = {"parsed": {"fields": {"scene": {"v": "8", "conf": 0.9, "how": "x"}, "shot": {"v": "2", "conf": 0.9, "how": "x"}}, "labels": [], "text": ""}, "frame": fr, "stats": {}}
    R._thumb_file = lambda *a, **k: "x.jpg"
    assert sorted(R.apply(l.jid, "A001C001.mov", res)) == []                                         # shot is undone, scene typed: nothing
    assert sorted(R.apply(l.jid, "A001C002.mov", res)) == ["scene", "shot"]                          # the OCR value passed the vote: it replaces the agent's
    assert users(l, "A001C002.mov")["scene"]["src"] == "slate"
    with pytest.raises(A.Refused):
        A.undo_agent(cid(l, "A001C003.mov"))


def test_ocr_never_replaces_a_typed_value_and_agent_never_beats_it(world):
    l = world
    slate.set_fields(l.jid, "A001C001.mov", {"scene": "7"})
    fr = {"jpeg": b"\xff\xd8\xff\xd9", "t": 1.0, "region": "head", "upside_down": False}
    R._thumb_file = lambda *a, **k: "x.jpg"
    res = {"parsed": {"fields": {"scene": {"v": "8", "conf": 0.9, "how": "x"}}, "labels": [], "text": ""}, "frame": fr, "stats": {}}
    assert R.apply(l.jid, "A001C001.mov", res) == [] and users(l, "A001C001.mov")["scene"]["v"] == "7"


def test_setting_off_refuses_everything(world):
    db.set_setting("slate_agent_fill", False)
    for f in (lambda: A.fill(cid(world, "A001C001.mov"), {"scene": "1"}, "dit", "clear"), lambda: A.claim(cid(world, "A001C001.mov"), "dit"), lambda: A.skip(cid(world, "A001C001.mov"), "dit")):
        with pytest.raises(A.Refused) as e:
            f()
        assert "switched off" in str(e.value)
    assert not users(world, "A001C001.mov")


# ---------------------------------------------------------------------------------------------------------------- claims
def test_claim_blocks_another_run_and_expires(world):
    l = world
    A.claim(cid(l, "A001C001.mov"), "dit", owner="dit@slot0")
    with pytest.raises(A.Refused) as e:
        A.fill(cid(l, "A001C001.mov"), {"scene": "1"}, "dit", "clear", owner="dit@slot1")
    assert "claimed" in str(e.value)
    assert A.fill(cid(l, "A001C001.mov"), {"scene": "1"}, "dit", "clear", owner="dit@slot0")["filled"]       # the owner of the claim may; it is released by the fill
    assert not A._claim_live(meta_of(l, "A001C001.mov"))
    A.claim(cid(l, "A001C002.mov"), "dit", owner="dit@slot0")
    db.run("UPDATE clip SET meta_json=json_set(meta_json,'$.slate_claim.until_ms',1) WHERE rel='A001C002.mov'")
    assert A.fill(cid(l, "A001C002.mov"), {"scene": "2"}, "dit", "clear", owner="dit@slot1")["filled"]       # an expired claim blocks nobody


def test_only_the_mac_that_authored_the_clip_is_asked(world):
    l = world
    node.seed(1, name="Other", peer=None, recovering=False)                       # this Mac is slot 1; the seeded job id belongs to slot 0
    assert not A.owned(l.jid)
    assert A.pending() == [] and len(A.pending(scope="all")) == 2
    with pytest.raises(A.Refused) as e:
        A.fill(cid(l, "A001C001.mov"), {"scene": "1"}, "dit", "clear")
    assert "other Mac" in str(e.value)


# ---------------------------------------------------------------------------------------------------------------- pending
def test_pending_lists_found_slates_with_empty_fields_and_context(world):
    l = world
    p = A.pending()
    assert [x["clip_name"] for x in p] == ["A001C001.mov", "A001C002.mov"]                       # the clip without a slate is not listed
    x = p[0]
    assert x["clip_id"] == cid(l, "A001C001.mov") and x["card"] == "A001" and x["project"] == "2026-11-TEST-R4" and x["empty_fields"] == ["scene", "shot", "take"]
    assert x["optional_fields"] == ["roll", "camera"] and x["neighbours"]["previous"] is None and x["neighbours"]["next"]["clip_name"] == "A001C002.mov"
    assert x["frames"] and all("url" in f and "tc" in f for f in x["frames"]) and x["board_crops"]
    A.fill(cid(l, "A001C001.mov"), {"scene": "12", "shot": "1"}, "dit", "clear")
    p = A.pending(include_checked=True)
    assert p[0]["empty_fields"] == ["take"] and p[1]["neighbours"]["previous"]["scene"] == "12" and p[1]["neighbours"]["previous"]["provenance"]["scene"] == "agent:dit"
    assert [x["clip_name"] for x in A.pending()] == ["A001C002.mov"]                              # the agent answered for A001C001's reading: not asked again
    A.claim(cid(l, "A001C002.mov"), "dit", owner="dit@slot0")
    assert A.pending() == []                                                                       # claimed
    # a NEW reading of the slate makes the clip eligible again
    db.run("UPDATE clip SET meta_json=json_set(meta_json,'$.slate_read.at','2026-11-09T10:00:00') WHERE rel='A001C001.mov'")
    assert [x["clip_name"] for x in A.pending()] == ["A001C001.mov"]


def test_a_suggestion_waiting_for_a_person_is_not_asked_again(world):
    A.fill(cid(world, "A001C001.mov"), {"scene": "1"}, "dit", "unsure")
    assert [x["clip_name"] for x in A.pending()] == ["A001C002.mov"]
    A.dismiss_suggestion(cid(world, "A001C001.mov"))
    assert [x["clip_name"] for x in A.pending()] == ["A001C002.mov"]                              # dismissed: the agent has answered for this reading


# ---------------------------------------------------------------------------------------------------------------- the two-Mac merge
def test_merge_order_typed_slate_undone_agent():
    e = lambda src=None, ts="2026-11-08T10:00:00.000Z", by=0: ({"v": "x", "ts": ts, "by": by, **({"src": src} if src else {})})
    older, newer = "2026-11-08T10:00:00.000Z", "2026-11-08T11:00:00.000Z"
    assert dual.entry_key(e(None, older)) > dual.entry_key(e("slate", newer)) > dual.entry_key(e("agent-undone", newer)) > dual.entry_key(e("agent:dit", older))
    assert dual.entry_key(e("agent-undone", newer)) > dual.entry_key(e("agent-undone", older))
    assert dual.entry_key(e("agent:dit", older)) > dual.entry_key(e("agent:dit", newer))        # two agent fills: the first one stays


def _merge(local_user=None, incoming_user=None, local_extra=None, incoming_extra=None):
    """What clip row results on THIS Mac when the other Mac's row for the same clip arrives."""
    class Cur:
        def __init__(self, m): self.m = m
        def execute(self, *a): return self
        def fetchone(self): return (json.dumps(self.m),)
    a = {"user": local_user or {}, **(local_extra or {})}
    b = {"user": incoming_user or {}, **(incoming_extra or {})}
    row = {"job_id": 1, "rel": "x.mov", "meta_json": json.dumps(b)}
    dual._merge_clip_user(Cur(a), row)
    return json.loads(row["meta_json"])


def test_a_typed_value_on_either_mac_beats_an_agent_value():
    typed_old = {"scene": {"v": "7", "ts": "2026-11-08T09:00:00.000Z", "by": 1}}
    agent_new = {"scene": {"v": "8", "ts": "2026-11-08T12:00:00.000Z", "by": 0, "src": "agent:dit"}}
    assert _merge(typed_old, agent_new)["user"]["scene"]["v"] == "7"                                # typed here, agent arrives: typed stays
    assert _merge(agent_new, typed_old)["user"]["scene"]["v"] == "7"                                # agent here, typed arrives: typed wins
    slate_old = {"scene": {"v": "5", "ts": "2026-11-08T08:00:00.000Z", "by": 0, "src": "slate"}}
    assert _merge(agent_new, slate_old)["user"]["scene"]["v"] == "5"
    a1 = {"scene": {"v": "8", "ts": "2026-11-08T12:00:00.000Z", "by": 0, "src": "agent:dit"}}
    a2 = {"scene": {"v": "9", "ts": "2026-11-08T13:00:00.000Z", "by": 1, "src": "agent:dit"}}
    assert _merge(a1, a2)["user"]["scene"]["v"] == "8" and _merge(a2, a1)["user"]["scene"]["v"] == "8"
    undone = {"scene": {"v": "", "ts": "2026-11-08T14:00:00.000Z", "by": 0, "src": "agent-undone"}}
    assert _merge(a1, undone)["user"]["scene"]["v"] == "" and _merge(undone, a1)["user"]["scene"]["v"] == ""


def test_suggestion_claim_and_checked_mark_travel_newest_wins():
    old = {"slate_suggest": {"status": "open", "ts": "2026-11-08T10:00:00.000Z", "fields": {"scene": "1"}}}
    new = {"slate_suggest": {"status": "dismissed", "ts": "2026-11-08T11:00:00.000Z", "fields": {"scene": "1"}}}
    assert _merge(None, None, new, old)["slate_suggest"]["status"] == "dismissed"                  # a dismissal made here is not undone by the older row
    assert _merge(None, None, old, new)["slate_suggest"]["status"] == "dismissed"                  # and a dismissal arriving replaces the older open one
    assert _merge(None, None, {"slate_agent": {"ts": "2026-11-08T11:00:00.000Z", "result": "skipped"}}, {})["slate_agent"]["result"] == "skipped"


# ---------------------------------------------------------------------------------------------------------------- the door over HTTP
def call(port, method, path, body=None, agent=None, token=None, raw=False):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
        h["X-DIT-Agent"] = agent or ""
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            d = x.read()
            return x.status, (d if raw else json.loads(d.decode() or "{}"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


@pytest.fixture
def srv(world):
    server.HUB = type("H", (), {"live": True, "running": {}, "vols": {}})()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    world.dit, world.pp = door.issue("dit", "full"), door.issue("post-agent", "read")
    yield world, a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def test_door_rights_only_dit_fills_or_suggests(srv):
    l, pa, pb = srv
    c = cid(l, "A001C001.mov")
    body = {"fields": {"scene": "12"}, "agent": "dit", "confidence": "clear"}
    assert call(pa, "POST", "/api/door/slates/%s/fill" % c, body)[0] == 401                                           # no token
    code, j = call(pa, "POST", "/api/door/slates/%s/fill" % c, {**body, "agent": "post-agent"}, "post-agent", l.pp)
    assert code == 403 and "read only" in j["error"]
    for v in ("claim", "skip"):
        assert call(pa, "POST", "/api/door/slates/%s/%s" % (c, v), {}, "post-agent", l.pp)[0] == 403
    assert call(pa, "POST", "/api/door/slates/%s/fill" % c, {**body, "agent": "someone-else"}, "dit", l.dit)[0] == 400   # the body cannot name another agent
    assert not users(l, "A001C001.mov")
    code, j = call(pa, "POST", "/api/door/slates/%s/fill" % c, body, "dit", l.dit)
    assert code == 200 and j["ok"] and j["filled"] == {"scene": "12"} and j["undo"].endswith("/slate/undo-agent")
    assert call(pb, "POST", "/api/door/slates/%s/fill" % c, body, "dit", l.dit)[0] == 403                             # never over the tailnet listener
    # reads need no token, from either listener
    code, j = call(pb, "GET", "/api/door/slates/pending")
    assert code == 200 and j["enabled"] and [x["clip_name"] for x in j["clips"]] == ["A001C002.mov"]
    log = db.q("SELECT agent,verb,outcome FROM door_log ORDER BY id")
    assert ("post-agent", "slate.fill") in [(x["agent"], x["verb"]) for x in log] and any(x["outcome"].startswith("done") for x in log)


def test_setting_through_the_settings_route_and_refusal_over_http(srv):
    l, pa, pb = srv
    c = cid(l, "A001C001.mov")
    assert call(pa, "POST", "/api/settings", {"slate_agent_fill": "yes"})[0] == 400
    assert call(pa, "POST", "/api/settings", {"slate_agent_fill": False})[0] == 200 and db.get_setting("slate_agent_fill") is False
    code, j = call(pa, "POST", "/api/door/slates/%s/fill" % c, {"fields": {"scene": "1"}, "confidence": "clear"}, "dit", l.dit)
    assert code == 409 and "switched off" in j["error"]
    assert call(pa, "GET", "/api/door/slates/pending")[1]["enabled"] is False
    assert any(x["outcome"].startswith("refused") for x in db.q("SELECT outcome FROM door_log WHERE verb='slate.fill'"))
    call(pa, "POST", "/api/settings", {"slate_agent_fill": True})
    assert db.get_setting("slate_agent_fill") is True


def test_person_routes_accept_dismiss_undo(srv):
    l, pa, pb = srv
    c1, c2, c3 = cid(l, "A001C001.mov"), cid(l, "A001C002.mov"), cid(l, "A001C003.mov")
    call(pa, "POST", "/api/door/slates/%s/fill" % c1, {"fields": {"scene": "4", "take": "2"}, "confidence": "unsure", "note": "faint"}, "dit", l.dit)
    code, j = call(pa, "POST", "/api/clip/%s/slate/accept-suggestion" % c1, {})
    assert code == 200 and j["filled"] == {"scene": "4", "take": "2"}
    call(pa, "POST", "/api/door/slates/%s/fill" % c2, {"fields": {"scene": "9"}, "confidence": "unsure"}, "dit", l.dit)
    assert call(pa, "POST", "/api/clip/%s/slate/dismiss-suggestion" % c2, {})[0] == 200
    assert call(pa, "POST", "/api/clip/%s/slate/dismiss-suggestion" % c2, {})[0] == 409
    call(pa, "POST", "/api/door/slates/%s/fill" % c2, {"fields": {"shot": "1"}, "confidence": "clear"}, "dit", l.dit)
    code, j = call(pa, "POST", "/api/clip/%s/slate/undo-agent" % c2, {})
    assert code == 200 and j["cleared"] == ["shot"] and users(l, "A001C002.mov")["shot"]["v"] == ""
    assert call(pa, "POST", "/api/clip/%s/slate/undo-agent" % c3, {})[0] == 409


def test_ui_contract_shapes_restore_and_light_pending(srv, monkeypatch):
    l, pa, pb = srv
    monkeypatch.setattr(A, "NET_CHECK", lambda: True); A._net["t"] = 0
    c1 = cid(l, "A001C001.mov")
    code, j = call(pa, "GET", "/api/door/slates/pending?count=1")
    assert code == 200 and j["n"] == 2 and j["online"] is True and j["clips"][0] == {"job_id": l.jid, "rel": "A001C001.mov"}
    assert "frames" in call(pa, "GET", "/api/door/slates/pending")[1]["clips"][0]
    call(pa, "POST", "/api/door/slates/%s/fill" % c1, {"fields": {"scene": "4"}, "confidence": "unsure", "note": "faint"}, "dit", l.dit)
    lib = __import__("dit.api", fromlist=["x"]).library(None)
    assert next(x for x in lib if x["clip_id"] == c1)["suggestion"] == {"fields": {"scene": "4"}, "agent": "dit", "note": "faint"}
    code, j = call(pa, "POST", "/api/clip/%s/slate/dismiss-suggestion" % c1, {})
    assert code == 200 and j["suggestion"] is None
    code, j = call(pa, "POST", "/api/clip/%s/slate/restore-suggestion" % c1, {})
    assert code == 200 and j["suggestion"]["fields"] == {"scene": "4"}
    assert call(pa, "POST", "/api/clip/%s/slate/restore-suggestion" % c1, {})[0] == 409                 # not dismissed any more
    code, j = call(pa, "POST", "/api/clip/%s/slate/accept-suggestion" % c1, {})
    assert code == 200 and j["suggestion"] is None and j["user"]["scene"]["v"] == "4"
    call(pa, "POST", "/api/door/slates/%s/fill" % cid(l, "A001C002.mov"), {"fields": {"shot": "2"}, "confidence": "clear"}, "dit", l.dit)
    code, j = call(pa, "POST", "/api/clip/%s/slate/undo-agent" % cid(l, "A001C002.mov"), {})
    assert code == 200 and "user" in j and j["suggestion"] is None
    assert "slate_agent_fill" in config.DEFAULTS                                                          # so /api/state settings carries it


# ---------------------------------------------------------------------------------------------------------------- frames cut on request
def test_frame_and_crop_come_from_the_verified_copy(world):
    ff = meta.tool("ffmpeg")
    if not ff:
        pytest.skip("no ffmpeg")
    l = world
    d = db.one("SELECT root, rel_dir FROM job_dest WHERE job_id=? LIMIT 1", (l.jid,))
    folder = os.path.join(d["root"], d["rel_dir"])
    os.makedirs(folder, exist_ok=True)
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=2", "-pix_fmt", "yuv420p", os.path.join(folder, "A001C001.mov")], check=True)
    j = A.frame_jpeg(l.jid, "A001C001.mov", 1.0, 400)
    assert j[:2] == b"\xff\xd8" and len(j) > 500
    assert A.crop_jpeg(l.jid, "A001C001.mov", 1.0)[:2] == b"\xff\xd8"
    with pytest.raises(KeyError):
        A.frame_jpeg(l.jid, "A001C002.mov", 1.0)                                                    # that file is not in the copy


# ---------------------------------------------------------------------------------------------------------------- when the runner starts
@pytest.fixture
def trig(world, monkeypatch):
    spawned = []

    class P:
        def poll(self): return None
    monkeypatch.setattr(A, "AUTO", True)
    monkeypatch.setattr(A, "DEBOUNCE_S", 0.15)
    monkeypatch.setattr(A, "RETRY_S", (0.2, 0.2))
    monkeypatch.setattr(A, "CLAUDE_CHECK", lambda: "/bin/claude")
    monkeypatch.setattr(A, "NET_CHECK", lambda: True)
    monkeypatch.setattr(A, "SPAWN", lambda: spawned.append(time.time()) or P())
    A._state.update(timer=None, proc=None, retry=0)
    power.FAKE = None
    yield world, spawned
    if A._state["timer"]:
        A._state["timer"].cancel()
    power.FAKE = None


def wait(cond, secs=3.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_events_are_debounced_into_one_run(trig):
    l, spawned = trig
    for _ in range(5):
        A.kick("found-unread"); time.sleep(0.03)
    assert wait(lambda: spawned) and len(spawned) == 1
    time.sleep(0.4)
    assert len(spawned) == 1                                                                         # nothing polls: no second start
    A.kick("again")                                                                                  # a run is going (the fake process never ends): not started twice
    time.sleep(0.5)
    assert len(spawned) == 1


@pytest.mark.parametrize("why", ["setting", "claude", "pending", "offload", "battery", "offline"])
def test_the_runner_only_starts_when_every_condition_holds(trig, monkeypatch, why):
    l, spawned = trig
    transient = why in ("offload", "battery", "offline")
    if why == "setting": db.set_setting("slate_agent_fill", False)
    if why == "claude": monkeypatch.setattr(A, "CLAUDE_CHECK", lambda: None)
    if why == "pending": db.run("UPDATE clip SET meta_json=json_remove(meta_json,'$.slate_read')")
    if why == "offload": db.run("UPDATE job SET state='running'")
    if why == "battery": power.FAKE = {"pct": 9, "ac": False, "charging": False}; db.set_setting("power_saver", {"on": True, "auto": True, "floor_pct": 30}); power._cache["v"] = None
    if why == "offline": monkeypatch.setattr(A, "NET_CHECK", lambda: False)
    A.kick("x")
    time.sleep(0.4 if transient else 0.7)
    assert spawned == []
    if transient:                                                                                    # offline etc. just waits, retried a bounded number of times, then starts when it clears
        if why == "offload": db.run("UPDATE job SET state='done'")
        if why == "battery": power.FAKE = {"pct": 90, "ac": True}; power._cache["v"] = None
        if why == "offline": monkeypatch.setattr(A, "NET_CHECK", lambda: True)
        assert wait(lambda: spawned, 2.0)
    if not transient:
        ok, reason, tr = A.can_run()
        assert not ok and tr is False                                                                # a missing setting / CLI / pending work is not retried by timer


def test_light_battery_floor_is_15_percent(trig):
    power.FAKE = {"pct": 16, "ac": False, "charging": False}
    db.set_setting("power_saver", {"on": True, "auto": True, "floor_pct": 30}); power._cache["v"] = None
    assert A.can_run()[0]
    power.FAKE = {"pct": 14, "ac": False, "charging": False}; power._cache["v"] = None
    assert not A.can_run()[0]


def test_an_unconfigured_process_never_starts_a_runner(world, monkeypatch):
    monkeypatch.setattr(A, "AUTO", False)
    monkeypatch.setattr(A, "SPAWN", lambda: (_ for _ in ()).throw(AssertionError("must not run")))
    A.kick("x"); time.sleep(0.2)
    assert A._state["timer"] is None


# ---------------------------------------------------------------------------------------------------------------- the runner with a fake claude
def load_runner():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "slate-agent-run")
    spec = importlib.util.spec_from_loader("slate_agent_run", importlib.machinery.SourceFileLoader("slate_agent_run", p))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def test_runner_verdict_rules():
    R_ = load_runner()
    item = {"empty_fields": ["scene", "shot", "take"], "optional_fields": ["roll"]}
    ans = {"board_visible": True, "scene": {"value": "12a", "certainty": "clear", "why": "top left box"}, "shot": {"value": "3", "certainty": "clear", "why": ""},
           "take": {"value": "4", "certainty": "unsure", "why": "4 or 9"}, "roll": {"value": "A003", "certainty": "clear", "why": "roll line"}, "camera": {"value": "B", "certainty": "clear", "why": "x"}}
    clear, unsure, note = R_.verdict(ans, item)
    assert clear == {"scene": "12A", "roll": "A003"} and unsure == {"shot": "3", "take": "4"}                    # no reason given: only unsure; camera was not wanted
    assert R_.verdict({"board_visible": False, "note": "no board"}, item) == ({}, {}, "no board")
    assert R_.verdict(None, item)[:2] == ({}, {})
    c, u, _ = R_.verdict({"scene": {"value": "A;DROP", "certainty": "clear", "why": "w"}}, item)
    assert c == {} and u == {"scene": "A;DROP"}                                                                 # odd characters: never "clear" (the door then refuses the shape)


FAKE_CLAUDE = """#!/usr/bin/env python3
import json, sys
p = sys.stdin.read()
assert "--tools" in sys.argv and sys.argv[sys.argv.index("--tools") + 1] == "Read", sys.argv
assert "Bash" not in " ".join(sys.argv), sys.argv
ans = {"board_visible": True, "scene": {"value": "12A", "certainty": "clear", "why": "top left"}, "shot": {"value": "3", "certainty": "unsure", "why": "3 or 8"},
       "take": {"value": "", "certainty": "none", "why": "blank"}, "roll": {"value": "", "certainty": "none", "why": ""}, "camera": {"value": "", "certainty": "none", "why": ""}, "note": "fake"}
if p.startswith("Clip A001C002"):
    ans = {"board_visible": True, "scene": {"value": "", "certainty": "none", "why": "blank"}, "shot": {"value": "", "certainty": "none", "why": ""}, "take": {"value": "", "certainty": "none", "why": ""}}
print(json.dumps({"type": "result", "result": "Here: " + json.dumps(ans)}))
"""


def test_runner_end_to_end_with_a_fake_claude(srv, tmp_path, monkeypatch):
    l, pa, pb = srv
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    state = tmp_path / "state"
    (state / "door").mkdir(parents=True)
    (state / "door" / "dit.token").write_text(l.dit)
    for k, v in (("DIT_DOOR_URL", "http://127.0.0.1:%d" % pa), ("DIT_STATE_DIR", str(state)), ("DIT_SLATE_AGENT_SCRATCH", str(state / "scratch")), ("DIT_CLAUDE", str(fake))):
        monkeypatch.setenv(k, v)
    # frames: give the clips a stored slate thumbnail so there is an image to fetch
    from helpers_lite import jpeg
    tdir = config.path("thumbs", str(l.jid)); os.makedirs(tdir, exist_ok=True)
    name = "s.jpg"; jpeg(os.path.join(tdir, name))
    db.run("UPDATE clip SET meta_json=json_set(meta_json,'$.slate_read.thumb',?) WHERE rel!='A001C003.mov'", (name,))
    out = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "slate-agent-run"), "--max-clips", "5"],
                         capture_output=True, text=True, env=os.environ.copy(), timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    u1, u2 = users(l, "A001C001.mov"), users(l, "A001C002.mov")
    assert "scene" in u1, out.stdout + out.stderr
    assert u1["scene"] == {**u1["scene"], "v": "12A", "src": "agent:dit"} and "shot" not in u1                         # clear -> filled; unsure -> suggestion only
    assert meta_of(l, "A001C001.mov")["slate_suggest"]["fields"] == {"shot": "3"} and not u2
    assert meta_of(l, "A001C002.mov")["slate_agent"]["result"] == "skipped"
    assert A.pending() == []                                                                          # both answered: nobody is asked twice
    assert not A._claim_live(meta_of(l, "A001C001.mov"))
    # a second runner at the same time is refused by the lock
    import fcntl
    os.makedirs(state / "scratch", exist_ok=True)
    held = open(state / "scratch" / "run.lock", "w"); fcntl.flock(held, fcntl.LOCK_EX)
    again = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "slate-agent-run")], capture_output=True, text=True, env=os.environ.copy(), timeout=30)
    assert again.returncode == 3
    held.close()


def test_the_package_has_no_delete_or_format_code_in_the_new_module():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dit", "slateagent.py")).read()
    import re
    assert not re.search(r"os\.remove|os\.unlink|rmtree|os\.rmdir|shutil\.move|os\.replace|\.truncate\(", src)
