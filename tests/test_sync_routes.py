"""The sync / names / multicam routes: window-only writes (page token), never over the tailnet, refused on a fenced Mac, bounds and plain errors, the card JSON for the
cleared-to-format panel, export option reasons, the agent door verbs, the audit chain. Synthetic media only; two listeners on loopback, no browser."""
import json, os, urllib.request, urllib.error
from types import SimpleNamespace
import numpy as np
import pytest
from helpers_lite import lite
import avsynth as S
from test_avsync import R, mic, sl, wav_card, cam_card
from dit import db, audit, avsync, names, door, multicam
import server


def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            raw = x.read()
            return x.status, (json.loads(raw) if x.headers.get("Content-Type", "").startswith("application/json") else raw), dict(x.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}"), dict(e.headers)
        except ValueError:
            return e.code, raw, dict(e.headers)


@pytest.fixture
def srv(lite, monkeypatch):
    monkeypatch.setattr(server, "HUB", SimpleNamespace(live=True))
    monkeypatch.setattr(server, "PAGE_TOKEN", "tok123")
    monkeypatch.setattr(server, "READY", True)
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def ck(port):
    return {"Cookie": "dit_page_%d=tok123" % port}


def pid():
    return db.one("SELECT id FROM project")["id"]


def scene(lite):
    x = S.speech(70, R, 41)
    wj, wr = wav_card(lite, "SND", x)
    vj, vr = cam_card(lite, "CAMA", mic(sl(x, 12.36, 20), 3), "10:00:12:09")
    avsync.sweep()
    return (wj, wr), (vj, vr)


WRITES = [("/api/names", {"project_id": 1, "scope": "angle", "ref": "{}", "name": "x"}), ("/api/mc/regroup", {"members": []}), ("/api/mc/split", {"gid": "m0"}),
          ("/api/mc/nudge", {"gid": "m0", "vjob": 1, "vrel": "a"}), ("/api/mc/rename", {"gid": "m0", "name": "x"}), ("/api/mc/release", {"gid": "m0"}),
          ("/api/sync/pair", {"vjob": 1, "vrel": "a", "ajob": 1, "arel": "b"}), ("/api/sync/unpair", {"vjob": 1, "vrel": "a"}), ("/api/sync/nudge", {"vjob": 1, "vrel": "a", "ajob": 1, "arel": "b"}),
          ("/api/sync/release", {"vjob": 1, "vrel": "a"})]


def test_every_write_route_needs_the_page_cookie_and_is_refused_over_the_tailnet_even_with_remote_actions(lite, srv):
    pa, pb = srv
    for path, body in WRITES:
        code, j, _h = req(pa, "POST", path, body)
        assert code == 403 and "window" in j["error"], (path, code, j)                     # no cookie
        code, j, _h = req(pa, "POST", path, body, {"Cookie": "dit_page_%d=wrong" % pa})
        assert code == 403, (path, code)
    db.set_setting("remote_actions", True)
    for path, body in WRITES:
        code, j, _h = req(pb, "POST", path, body)
        assert code == 403 and "owner action" in j["error"], (path, code, j)               # the tailnet listener: never, remote actions or not
        code, j, _h = req(pb, "POST", path, body, ck(pb))
        assert code == 403, (path, code)
    db.set_setting("remote_actions", False)


def test_writes_are_refused_when_this_mac_is_fenced(lite, srv, monkeypatch):
    pa, pb = srv
    monkeypatch.setattr(server, "_live", lambda: False)
    for path, body in WRITES:
        code, j, _h = req(pa, "POST", path, body, ck(pa))
        assert code == 409 and "not the primary" in j["error"], (path, code, j)


def test_names_route_bounds_plain_errors_audit_and_conflict(lite, srv):
    pa, pb = srv
    (wj, wr), v = scene(lite)
    key = avsync.recorder_key(next(c for c in avsync.load_clips(pid()) if c["key"] == (wj, wr)))
    base = {"project_id": pid(), "scope": "file", "ref": names.file_ref(wj, wr), "ch": 1}
    code, j, _h = req(pa, "POST", "/api/names", {**base, "name": "Host"}, ck(pa))
    assert code == 200 and j["ok"] and j["effective"]["name"] == "Host" and j["previous"] == "Boom"
    tail = [l for l in audit.tail(20) if l.get("a") == "names_set"]
    assert tail and tail[-1]["who"] == "owner" and tail[-1]["via"] == "page" and tail[-1].get("sha256")
    code, j, _h = req(pa, "POST", "/api/names", {**base, "name": "x" * 33}, ck(pa))
    assert code == 400 and j["ok"] is False and "32" in j["error"]
    code, j, _h = req(pa, "POST", "/api/names", {**base, "ch": 99, "name": "X"}, ck(pa))
    assert code == 400 and "between 1 and 64" in j["error"]
    code, j, _h = req(pa, "POST", "/api/names", {**base, "scope": "nope", "name": "X"}, ck(pa))
    assert code == 400
    code, j, _h = req(pa, "POST", "/api/names", {**base, "ch": 2, "name": "host"}, ck(pa))
    assert code == 422 and "both be called" in j["error"]                                  # a name that clashes inside one file
    code, j, _h = req(pa, "POST", "/api/names", {**base, "ch": 2, "name": "host", "swap_with": 1}, ck(pa))
    assert code == 200 and j["ok"]
    code, j, _h = req(pa, "POST", "/api/names", {"rows": [{**base, "name": "A%d" % i} for i in range(201)]}, ck(pa))
    assert code == 400 and "200" in j["error"]
    code, j, _h = req(pa, "POST", "/api/names", {**base, "name": ""}, ck(pa))               # Undo
    assert code == 200
    code, j, _h = req(pa, "GET", "/api/names?project_id=%d" % pid())
    assert code == 200 and j["recorders"][0]["channels"][0]["name"] in ("Boom", "Host") and "export_stale" in j and "conflicts" in j
    assert req(pa, "GET", "/api/names")[0] == 400


def test_sync_routes_card_report_health_and_unmatched_have_the_agreed_shape(lite, srv):
    pa, pb = srv
    (wj, wr), (vj, vr) = scene(lite)
    code, c, _h = req(pa, "GET", "/api/sync/card?job_id=%d" % vj)
    assert code == 200 and c["advisory"] is True and set(c["video"]) >= {"clips", "matched", "candidates", "not_placed", "waiting", "explained"} and "items" in c
    assert req(pa, "GET", "/api/sync/card?job_id=99999")[0] == 404
    assert req(pa, "GET", "/api/sync/card?job_id=abc")[0] == 400
    code, r, _h = req(pa, "GET", "/api/sync/report?job_id=%d" % wj)
    assert code == 200 and r["rolls"][0]["files"][0]["linked"] == ["CLIP.mov"]
    code, body, h = req(pa, "GET", "/api/sync/report?job_id=%d&fmt=csv" % wj)
    assert code == 200 and h["Content-Type"] == "text/csv" and b"SSND.WAV" in body
    code, body, h = req(pa, "GET", "/api/sync/report?job_id=%d&fmt=html" % wj)
    assert code == 200 and h["Content-Type"].startswith("text/html") and b"<table>" in body
    assert req(pa, "GET", "/api/sync/report?job_id=%d&fmt=xml" % wj)[0] == 400
    assert req(pa, "GET", "/api/sync/health")[0] == 200
    un = req(pa, "GET", "/api/sync/unmatched")[1]
    assert set(un) == {"video", "sound"}
    # the tailnet listener may READ this (it is status, not an action)
    assert req(pb, "GET", "/api/sync/card?job_id=%d" % vj)[0] == 200


def test_export_options_say_why_multicam_is_greyed_out(lite, srv):
    pa, pb = srv
    scene(lite)
    code, j, _h = req(pa, "GET", "/api/export/nle/targets?project_id=%d" % pid())
    assert code == 200
    opts = {o["id"]: o for o in j["options"]}
    assert opts["multicam"]["enabled"] is False and opts["multicam"]["reason"] == "there is only one camera in this scope"
    assert {"multicam", "names", "drift", "not_placed", "track_attr", "channels_on"} <= set(opts)
    assert opts["channels_on"]["enabled"] and opts["channels_on"]["values"] == ["default", "all"]


def test_multicam_routes_and_the_door(lite, srv):
    pa, pb = srv
    x = S.speech(100, R, 42)
    a = cam_card(lite, "CAMA", mic(sl(x, 0.5, 40), 1), None)
    b = cam_card(lite, "CAMB", mic(sl(x, 12.34, 40), 2), None)
    avsync.sweep(); multicam.sweep(audio_ok=True, force=True)
    code, g, _h = req(pa, "GET", "/api/mc/groups?project_id=%d" % pid())
    assert code == 200 and len(g["groups"]) == 1 and g["groups"][0]["angles"][1]["start_samples"] > 0
    gid = g["groups"][0]["gid"]
    code, r, _h = req(pa, "POST", "/api/mc/rename", {"gid": gid, "name": "Wide and close"}, ck(pa))
    assert code == 200 and r["name"] == "Wide and close"
    code, r, _h = req(pa, "POST", "/api/mc/nudge", {"gid": gid, "vjob": b[0], "vrel": b[1], "delta_frames": 99999999999}, ck(pa))
    assert code == 400 and "24 hours" in r["error"]
    code, r, _h = req(pa, "POST", "/api/mc/nudge", {"gid": gid, "vjob": b[0], "vrel": b[1], "delta_frames": 1}, ck(pa))
    assert code == 200 and r["group"]["locked"]
    code, r, _h = req(pa, "POST", "/api/mc/regroup", {"members": [{"vjob": a[0], "vrel": a[1]}, {"vjob": 9999, "vrel": "NOPE.mov"}]}, ck(pa))
    assert code == 400 and r["ok"] is False
    code, st, _h = req(pa, "GET", "/api/mc/state?job_id=%d&rel=%s" % (a[0], a[1]))
    assert code == 200 and st["gid"] == gid and st["state"] == "grouped"
    code, r, _h = req(pa, "POST", "/api/mc/release", {"gid": gid}, ck(pa))
    assert code == 200
    # the agent door: read verbs need no token; names.set / mc.* are dit-only writes stamped via='door:dit'
    tok = door.issue("dit", "full")
    hdr = {"Authorization": "Bearer " + tok, "X-DIT-Agent": "dit"}
    assert req(pa, "GET", "/api/door/read/mc.groups?project_id=%d" % pid())[0] == 200
    assert req(pa, "GET", "/api/door/read/names.list?project_id=%d" % pid())[0] == 200
    code, r, _h = req(pa, "POST", "/api/door/act", {"verb": "names.set", "args": {"project_id": pid(), "scope": "group", "ref": gid, "name": "Door name"}}, hdr)
    assert code == 200 and r["ok"]
    row = db.one("SELECT who, via FROM track_name ORDER BY id DESC LIMIT 1")
    assert row["via"] == "door:dit" and row["who"] == "dit"
    code, r, _h = req(pa, "POST", "/api/door/act", {"verb": "mc.release", "args": {"gid": gid}}, hdr)
    assert code == 200
    assert req(pa, "POST", "/api/door/act", {"verb": "names.set", "args": {}}, {"Authorization": "Bearer " + door.issue("post-agent", "read"), "X-DIT-Agent": "post-agent"})[0] == 403
