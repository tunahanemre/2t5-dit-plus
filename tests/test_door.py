"""Full agent door: dit token (everything incl. privileged), post-agent token (read only), never-verbs, eject refusal, loopback only, audit."""
import json, os, urllib.request, urllib.error
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, door, audit, projects, node, dual
import server


def call(port, method, path, body=None, agent=None, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
        h["X-DIT-Agent"] = agent or ""
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            return x.status, json.loads(x.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def test_post_producer_is_refused_on_every_write_verb_and_dit_is_not(w, srv):
    pa, pb = srv
    pid = new_project(w)
    dit_tok, pp_tok = door.issue("dit", "full"), door.issue("post-agent", "read")
    assert not any(dit_tok in open(door._path()).read() for _ in (0,))                        # only a hash is stored
    for verb in sorted(door.WRITE_VERBS):
        code, j = call(pa, "POST", "/api/door/act", {"verb": verb, "args": {}}, "post-agent", pp_tok)
        assert code == 403 and "read only" in j["error"], (verb, code, j)
        code, j = call(pa, "POST", "/api/door/act", {"verb": verb, "args": {}})
        assert code == 401, (verb, code, j)                                                  # no token at all
        code, j = call(pa, "POST", "/api/door/act", {"verb": verb, "args": {}}, "post-agent", "wrong")
        assert code == 401, (verb, code, j)
    # reads work for both, with or without a token
    assert call(pa, "GET", "/api/door/read/projects", None, "post-agent", pp_tok)[0] == 200
    assert call(pa, "GET", "/api/door/read/projects")[1]["projects"][0]["id"] == pid
    # dit can do the ordinary things
    code, j = call(pa, "POST", "/api/door/act", {"verb": "project.create", "args": {"name": "2026-11-DOORTEST-X", "client": "T"}}, "dit", dit_tok)
    assert code == 200 and j["ok"], j
    newp = j["id"]
    assert call(pa, "POST", "/api/door/act", {"verb": "day.create", "args": {"project_id": newp}}, "dit", dit_tok)[0] == 200
    cam = w.cams["Cam A"]
    code, j = call(pa, "POST", "/api/door/act", {"verb": "camera.expect", "args": {"scope": "camera", "id": cam, "settings": {"fps": 24}}}, "dit", dit_tok)
    assert code == 200 and j["set_here"] == {"fps": 24}
    code, j = call(pa, "POST", "/api/door/act", {"verb": "project.delete", "args": {"id": newp}}, "dit", dit_tok)
    assert code == 400 and "dual-active" in j["error"]                                       # a lone primary has no tombstones
    node.seed(0, name="TestMac", peer=None, recovering=False); dual.migrate()                 # now a node: deletes are synced tombstones
    # privileged: delete a project -> tombstone with an undo path; restore through the door
    code, j = call(pa, "POST", "/api/door/act", {"verb": "project.delete", "args": {"id": newp}}, "dit", dit_tok)
    assert code == 200 and j["undo"] == "/api/project/%s/restore" % newp
    assert call(pa, "POST", "/api/door/act", {"verb": "project.restore", "args": {"id": newp}}, "dit", dit_tok)[0] == 200
    # STUDIO-SYS-02 unlock is a dit-only privileged verb; the setting really flips and can be locked again
    assert call(pa, "POST", "/api/door/act", {"verb": "studio_sys_02.unlock", "args": {}}, "dit", dit_tok)[0] == 200 and db.get_setting("drive_copy_enabled") is True
    assert call(pa, "POST", "/api/door/act", {"verb": "studio_sys_02.lock", "args": {}}, "dit", dit_tok)[0] == 200 and db.get_setting("drive_copy_enabled") is False


def test_never_verbs_even_for_dit_and_loopback_only(w, srv):
    pa, pb = srv
    new_project(w)
    tok = door.issue("dit", "full")
    for verb in ("volume.format", "volume.erase", "media.delete", "file.delete", "offload.start_without_card", "card.format", "drive.format", "totally.unknown"):
        code, j = call(pa, "POST", "/api/door/act", {"verb": verb, "args": {}}, "dit", tok)
        assert code == 403 and "not an action any agent can take" in j["error"], (verb, code, j)
    # the tailnet (read-only) listener never takes a door write, even with the dit token
    code, j = call(pb, "POST", "/api/door/act", {"verb": "project.create", "args": {"name": "2026-11-NOPE-X"}}, "dit", tok)
    assert code == 403
    assert call(pb, "GET", "/api/door/read/projects")[0] == 200 and db.one("SELECT 1 FROM project WHERE name='2026-11-NOPE-X'") is None
    # every call is logged with the agent name, in the append-only table and in the hash-chained audit log; refusals too
    log = db.q("SELECT agent, verb, outcome FROM door_log")
    assert any(r["verb"] == "volume.format" and r["outcome"].startswith("refused") and r["agent"] == "dit" for r in log)
    assert any(r["a"] == "door" and r.get("agent") == "dit" for r in audit.tail(500)) and audit.verify_chain()["ok"]
    with pytest.raises(Exception):
        db.run("DELETE FROM door_log")
    # the page shows what the door did
    assert call(pa, "GET", "/api/door/read/door_log")[1]["log"]


def test_eject_is_refused_while_a_copy_runs_and_works_after(w, srv, monkeypatch):
    pa, _ = srv
    new_project(w)
    tok = door.issue("dit", "full")
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    db.set_setting("write_limits", {"DRV_B": 4})                                                # keep the copy running long enough to try
    name = card(w, "CAMA_A001", clips=3, size_kb=4000)
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    plug(w, name)
    wait_for(lambda: w.hub.running, 60, what="copy running")
    drv = db.one("SELECT id FROM drive WHERE name='DRV_B'")["id"]
    code, j = call(pa, "POST", "/api/door/act", {"verb": "drive.eject", "args": {"drive_id": drv}}, "dit", tok)
    assert code == 409 and "eject refused" in j["error"], (code, j)
    wait_for(lambda: db.one("SELECT 1 FROM job WHERE state='done'"), 240, what="job done")
    wait_for(lambda: not w.hub.running, 60, what="engine idle")
    from dit import volumes
    calls = []
    # the real `diskutil eject` leaves orphan disk-image helpers behind that disturb later tests on a disk-image rig: the test detaches the image itself (hdiutil), the
    # refusal logic above is what is under test; the call is the only thing replaced
    monkeypatch.setattr(volumes, "eject", lambda mount: (calls.append(mount), w.imgs.detach("DRV_B"), (True, "ejected"))[2])
    code, j = call(pa, "POST", "/api/door/act", {"verb": "drive.eject", "args": {"drive_id": drv}}, "dit", tok)
    assert calls == [b]
    assert code == 200, (code, j)
    wait_for(lambda: b not in w.hub.vols, 30, what="gone")


def test_read_live_and_read_projects_answer_directly_and_over_http(w, srv):
    """read() once assigned a local called `live`, which hid the imported live module in the whole function: read 'live' raised UnboundLocalError (HTTP 500 every time)."""
    pa, pb = srv
    assert isinstance(door.read(w.hub, "live", {}), dict)
    assert "projects" in door.read(w.hub, "projects", {})
    code, j = call(pa, "GET", "/api/door/read/live")
    assert code == 200, (code, j)
    code, j = call(pa, "GET", "/api/door/read/projects")
    assert code == 200 and "projects" in j, (code, j)
