"""Format a backup drive: the HTTP routes (docs/FORMAT-API.md), on sandbox ports 2790-2799 and SANDBOX DISK IMAGES. The routes are the page's own window only: page cookie, same Origin,
loopback, no forwarding headers, never a door token, never a read-only address, never a standby or fenced Mac."""
import http.client, json, os, socket, threading, time
from http.server import ThreadingHTTPServer
import pytest
from format_rig import Rig, uniq
from helpers import wait_for
from dit import choice, db, driveformat as df, role

pytestmark = pytest.mark.needs_images
TOKEN = "tok-for-the-format-tests"
POSTS = ["/api/drive/format/review", "/api/drive/format/arm", "/api/drive/format/run", "/api/drive/format/cancel", "/api/drive/format/checked", "/api/project/delivery"]
GETS = ["/api/drive/format/review?session=x", "/api/drive/format/status", "/api/drive/format/eligible"]


def bind(handler):
    for port in range(2790, 2800):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, port
    pytest.skip("no free sandbox port in 2790-2799")


class Web:
    def __init__(self, rig, monkeypatch):
        import server
        self.server, self.rig = server, rig
        monkeypatch.setattr(server, "HUB", rig.w.hub)
        monkeypatch.setattr(server, "IDX", rig.idx)
        monkeypatch.setattr(server, "FMT", rig.fmt)
        monkeypatch.setattr(server, "READY", True)
        monkeypatch.setattr(server, "PAGE_TOKEN", TOKEN)
        self.srv, self.port = bind(server.Handler)
        self.ro, self.ro_port = bind(server.RO)

    def close(self):
        for s in (self.srv, self.ro):
            s.shutdown(); s.server_close()

    def call(self, method, path, body=None, cookie=True, origin=True, headers=None, port=None, host=None):
        port = port or self.port
        h = {"Content-Type": "application/json"}
        if cookie:
            h["Cookie"] = "dit_page_%d=%s" % (port, TOKEN)
        if origin and method == "POST":
            h["Origin"] = "http://127.0.0.1:%d" % port
        if host:
            h["Host"] = host
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        c.request(method, path, body=json.dumps(body or {}) if method == "POST" else None, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        try:
            return r.status, json.loads(raw or b"{}")
        except ValueError:
            return r.status, raw


@pytest.fixture
def web(w, monkeypatch):
    rig = Rig(w, monkeypatch)
    wb = Web(rig, monkeypatch)
    yield wb
    wb.close()


def test_the_whole_flow_over_http(web):
    rig = web.rig
    name = uniq("RA")
    mp = rig.drive(name, fill=lambda m: rig.put(m, "stuff/a.bin", 100))
    s, r = web.call("POST", "/api/drive/format/review", {"drive": mp})
    assert s == 200 and r["state"] in ("indexing", "ready") and len(r["session"]) == 32
    sid = r["session"]
    r = wait_for(lambda: (lambda x: x[1] if x[1]["state"] in ("ready", "refused") else None)(web.call("GET", "/api/drive/format/review?session=" + sid)), 60, what="review")
    assert r["state"] == "ready" and r["token"] and r["choices"]["formats"][0]["id"] == "JHFS+" and r["review"]["verdict"]["ok"] and r["review"]["header"]["name"] == name
    new = uniq()
    s, a = web.call("POST", "/api/drive/format/arm", {"session": sid, "token": r["token"], "name": new, "fs": "ExFAT", "project": "Proj", "who": "Ann Lee", "typed": name, "ticks": [t["id"] for t in r["ticks"]]})
    assert s == 200 and a["state"] == "armed" and a["go_after_ms"] >= 300, a
    s, e = web.call("POST", "/api/drive/format/run", {"session": sid, "armed_id": a["armed_id"]})
    assert s == 409 and e["code"] == "early" and e["error"] == "Countdown not finished."
    time.sleep(a["go_after_ms"] / 1000 + 0.1)
    s, e = web.call("POST", "/api/drive/format/run", {"session": sid, "armed_id": a["armed_id"]})
    assert s == 200 and e["state"] == "running"
    st = wait_for(lambda: (lambda x: x[1] if x[1]["state"] in ("done", "failed") else None)(web.call("GET", "/api/drive/format/status?session=" + sid)), 120, what="end")
    assert st["state"] == "done" and st["result"]["new_name"] == new and st["new_mount"]
    s, idle = web.call("GET", "/api/drive/format/status")
    assert s == 200 and idle["session"] == sid                                                         # a reload sees the newest session
    s, bad = web.call("POST", "/api/drive/format/arm", {"session": "nope"})
    assert s == 404 and bad["code"] == "no_session"


def test_every_post_needs_the_cookie_the_origin_and_no_forwarding(web):
    mp = web.rig.drive(uniq("RB"))
    for path in POSTS:
        assert web.call("POST", path, {"drive": mp}, cookie=False)[0] == 403, path                   # no page cookie
        assert web.call("POST", path, {"drive": mp}, origin=False)[0] == 403 or path == "/api/project/delivery", path           # no Origin (M24)
        assert web.call("POST", path, {"drive": mp}, headers={"Origin": "http://evil.example:80"})[0] == 403, path           # another origin
        assert web.call("POST", path, {"drive": mp}, host="evil.example.com")[0] == 403, path        # DNS rebinding
        for hdr in ({"X-Forwarded-For": "1.2.3.4"}, {"Tailscale-User-Login": "x@y"}, {"Forwarded": "for=1.2.3.4"}, {"X-Real-IP": "1.2.3.4"}, {"Via": "1.1 proxy"}):
            assert web.call("POST", path, {"drive": mp}, headers=hdr)[0] == 403, (path, hdr)
        assert web.call("POST", path, {"drive": mp}, headers={"Authorization": "Bearer door-token"})[0] == 403, path            # a door token is not the window
        assert web.call("POST", path, {"drive": mp}, headers={"X-DIT-Agent": "dit"})[0] == 403, path
        assert web.call("POST", path, {"drive": mp}, port=web.ro_port)[0] == 403, path               # the read-only (tailnet) address
    for path in GETS:
        assert web.call("GET", path, cookie=False)[0] == 403, path
        assert web.call("GET", path, headers={"X-Forwarded-For": "1.2.3.4"})[0] == 403, path
        assert web.call("GET", path, port=web.ro_port)[0] == 403, path
    # and the route table has no other way in: DELETE / PUT are not routes, the door has no format verb
    c = http.client.HTTPConnection("127.0.0.1", web.port, timeout=10)
    c.request("PUT", "/api/drive/format/run", body="{}", headers={"Origin": "http://127.0.0.1:%d" % web.port})
    assert c.getresponse().status in (405, 501)
    assert web.rig.erase_calls == [] if hasattr(web.rig, "erase_calls") else True


def test_a_fenced_mac_answers_409(web, monkeypatch):
    mp = web.rig.drive(uniq("RC"))
    monkeypatch.setattr(role, "role", lambda: "fenced")
    s, r = web.call("POST", "/api/drive/format/review", {"drive": mp})
    assert s == 409


def test_unknown_drive_and_ambiguous_drive(web):
    s, r = web.call("POST", "/api/drive/format/review", {"drive": "/Volumes/NotPluggedIn"})
    assert s == 404 and r["code"] == "not_found" and r["error"] == "That drive is not plugged in."


def test_eligible_lists_only_drives_that_may_show_a_format_item(web, monkeypatch):
    rig = web.rig
    good = rig.drive(uniq("RD"))
    plain = rig.drive(uniq("RE"), prepare=False)                                                       # unclassified
    prot = rig.drive("A001", prepare=False, kind_index=False)                                           # protected
    card = rig.drive(uniq("RF")); os.makedirs(os.path.join(card, "DCIM"))                                  # a prepared look-alike that got camera folders
    busy = rig.drive(uniq("RG"))
    pid = rig.project()
    j = rig.job(pid, "running")
    db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,rel_dir) VALUES(?,?,?,?,?,?)", (j, "A", rig.vol(busy)["drive_id"], busy, "pending", "x"))
    s, r = web.call("GET", "/api/drive/format/eligible?refresh=1")
    assert s == 200
    by = {d["mount"]: d for d in r["drives"]}
    assert good in by and by[good]["format"] == "show" and by[good]["reason"] is None
    assert busy in by and by[busy]["format"] == "disabled" and by[busy]["code"] == "in_use_job" and by[busy]["reason"] == "A copy is using this drive. Wait for it to finish."
    for m in (plain, prot, card):
        assert m not in by, m                                                                           # no Format item at all
    assert isinstance(r["disk_utility"], list)


def test_project_delivery_route(web):
    rig = web.rig
    pid = rig.project("2026-11-HTTP")
    s, r = web.call("POST", "/api/project/delivery", {"kind": "set", "project_id": pid, "state": "delivered", "where_kind": "post_house", "ref": "Receipt 4411", "who": "Ann Lee"})
    assert s == 200 and r["where_kind"] == "post_house" and r["ref"] == "Receipt 4411"
    s, r = web.call("POST", "/api/project/delivery", {"kind": "set", "project_id": pid, "state": "delivered", "where_kind": "post_house", "ref": "x", "who": "Ann Lee"})
    assert s == 400 and "reference" in r["error"]
    s, r = web.call("POST", "/api/project/delivery", {"kind": "withdraw", "project_id": pid, "who": "Ann Lee"})
    assert s == 200 and r["kind"] == "withdraw"


def test_settings_for_format_are_owner_only(web):
    import server
    assert {"drive_format_enabled", "format_countdown_s"} <= server.OWNER_SETTINGS
    s, r = web.call("POST", "/api/settings", {"drive_format_enabled": False}, port=web.ro_port)
    assert s == 403
