"""Single-machine mode and groups: join codes (single use, time limited), slots, revoke, rotate, signed requests, a lone machine joining later."""
import os, threading, time
import pytest
from dit import db, config, group, projects, node


def _fresh_db(w, name):
    db._path = None
    db._local = threading.local()
    db.init(os.path.join(w.root, name))


def test_first_launch_is_single_machine_mode(w):
    s = group.start_single()
    assert s["mode"] == "single" and s["members"] == [] and s["codes_open"] == 0
    assert group.start_single()["mode"] == "single"
    with pytest.raises(group.Refused):
        group.invite()                                                  # nothing to invite to until it is a group


def _as(member, to, method, path, body=b"", **kw):
    """Headers as member `member` would send them to `to`: with the pair key that member holds (derived here by the keeper, the test's stand-in for the member)."""
    return group.sign(to, method, path, body, as_slot=member, key_hex=kw.pop("key_hex", None) or group._derive(group._get("secret"), member, to), **kw)


def test_codes_slots_revoke_rotate_and_signatures(w):
    group.start_single()
    g = group.make_group("MacBook", "100.64.0.1:2560")
    assert g["mode"] == "group" and [m["slot"] for m in g["members"]] == [0]
    inv = group.invite("owner", 600, "100.64.0.1:2560")
    code = inv["code"]
    assert len(code.replace("-", "")) == 20 and inv["qr_svg"].startswith("<svg") and code in inv["qr_text"]
    assert not any(code in str(r) for r in db.q("SELECT * FROM grp_code"))                      # only a hash is kept
    r1 = group.join_request(code, "uuid-mini", "Mac mini", "100.64.0.2:2560")
    assert r1["slot"] == 1 and group.unwrap(r1["keys"]["0"], code) == group._derive(group._get("secret"), 1, 0)     # the joiner gets its OWN pair keys, never the master
    assert "secret" not in r1
    with pytest.raises(group.Refused, match="already used"):
        group.join_request(code, "uuid-x", "Other")                                              # single use
    exp = group.invite("owner", -1)["code"]
    with pytest.raises(group.Refused, match="expired"):
        group.join_request(exp, "uuid-y", "Late")                                                # time limited
    with pytest.raises(group.Refused, match="not valid"):
        group.join_request("AAAA-BBBB-CCCC-DDDD-EEEE", "uuid-z", "Guess")
    r2 = group.join_request(group.invite()["code"], "uuid-air", "MacBook Air")
    assert r2["slot"] == 2 and {p["slot"] for p in r2["peers"]} == {0, 1}                        # slot assigned on join, members page data
    # signed requests: member 1 talks to the keeper (slot 0, this process)
    body = b'{"a":1}'
    h = _as(1, 0, "POST", "/api/node/x", body)
    assert group.verify(h, "POST", "/api/node/x", body) == 1
    with pytest.raises(group.Refused, match="replayed"):
        group.verify(h, "POST", "/api/node/x", body)
    with pytest.raises(group.Refused, match="bad signature"):
        group.verify(_as(1, 0, "POST", "/api/node/x", body), "POST", "/api/node/y", body)       # path changed
    with pytest.raises(group.Refused, match="bad signature"):
        group.verify(_as(1, 0, "POST", "/api/node/x", body), "POST", "/api/node/x", b"{}")      # body changed
    with pytest.raises(group.Refused, match="clock"):
        group.verify(_as(1, 0, "GET", "/p", ts=time.time() - 1000), "GET", "/p")
    with pytest.raises(group.Refused, match="unsigned"):
        group.verify({}, "GET", "/p")
    with pytest.raises(group.Refused, match="different member"):
        group.verify(_as(1, 2, "GET", "/p"), "GET", "/p")                                        # signed for slot 2, not for this machine
    # a member cannot sign as another: slot 2's key with slot 1's name is no signature
    with pytest.raises(group.Refused, match="bad signature"):
        group.verify(_as(1, 0, "GET", "/forge", key_hex=group._derive(group._get("secret"), 2, 0)), "GET", "/forge")
    # revoke: the member's requests stop at once, the others keep working; revoke ROTATES, so its keys are dead too
    e0 = group.epoch()
    group.revoke(1)
    assert group.epoch() == e0 + 1
    with pytest.raises(group.Refused, match="no longer"):
        group.verify(_as(1, 0, "GET", "/p", epoch_no=e0), "GET", "/p")
    with pytest.raises(group.Refused, match="older group key"):
        group.verify(_as(2, 0, "GET", "/p", epoch_no=e0), "GET", "/p")                           # old epoch: refused everywhere except the re-key route
    assert group.verify(_as(2, 0, "GET", "/p", epoch_no=group.epoch(), key_hex=group._derive(group._get("secret"), 2, 0)), "GET", "/p") == 2
    assert group.state()["epoch"] == e0 + 1 and [m["slot"] for m in group.state()["members"] if m["revoked_at"]] == [1]
    assert "secret" not in str(group.state())


def test_a_single_machine_that_worked_alone_joins_later_and_keeps_its_work(w):
    group.start_single()
    group.make_group("Keeper")
    code = group.invite()["code"]
    resp = group.join_request(code, "uuid-solo", "Solo Mac")
    master = group._get("secret")
    _fresh_db(w, "solo.db")                                                                     # the lone machine's own database, months of work in it
    group.start_single()
    pid = projects.create_project("2026-11-SOLO-WORK", "S")
    assert group.state()["mode"] == "single"
    s = group.accept_join(resp, code, "uuid-solo", "Solo Mac")
    assert s["mode"] == "group" and s["this_slot"] in (0, resp["slot"]) and group._get("secret") is None and group._get("my_slot") == "1"
    assert db.one("SELECT key FROM grp_pairkey WHERE peer=0")["key"] == group._derive(master, 1, 0)
    assert db.one("SELECT name FROM project WHERE id=?", (pid,))["name"] == "2026-11-SOLO-WORK"   # its own work is untouched
    assert {m["slot"] for m in s["members"]} == {0, 1}
