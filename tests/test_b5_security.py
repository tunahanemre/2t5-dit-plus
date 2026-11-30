"""Review batch B5: audio path traversal, page token, tailnet media, join-code exchange, settings validation, gzip + caching. No disk images."""
import gzip, json, os, urllib.request, urllib.error
import pytest
from conftest import new_project
from dit import db, group, avsync, config, slateai
import server


def req(port, method, path, body=None, headers=None):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(r, timeout=10) as x:
            return x.status, x.read(), dict(x.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()


def _job_with_file(w, rel="A.wav"):
    pid = new_project(w)
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-08"))
    root = os.path.join(w.root, "copy"); os.makedirs(os.path.join(root, "sub"), exist_ok=True)
    open(os.path.join(root, rel), "wb").write(b"RIFFxxxxWAVE")
    outside = os.path.join(w.root, "outside.wav"); open(outside, "wb").write(b"RIFFxxxxWAVE")
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, "done", db.now(), "S", "S", "S", "xxh64", 1, 0, 1, "/Volumes/S"))
    db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?)", (jid, "A", root, "complete", "", 1))
    db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, rel, 12, "h", "done", 1))
    return jid, root, outside


# ---- security-1 / sound-02: no ../ and no absolute path out of the copy ----
def test_media_path_refuses_traversal_and_unknown_files(w):
    jid, root, outside = _job_with_file(w)
    assert avsync.media_path(jid, "A.wav") == os.path.realpath(os.path.join(root, "A.wav"))
    rel_out = os.path.relpath(outside, root)                                   # ../outside.wav: a real file, outside the copy
    assert os.path.isfile(os.path.join(root, rel_out))
    assert avsync.media_path(jid, rel_out) is None
    assert avsync.media_path(jid, outside) is None                             # absolute
    assert avsync.media_path(jid, "sub/../../outside.wav") is None
    db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, rel_out, 1, "h", "done", 1))
    assert avsync.media_path(jid, rel_out) is None                             # even listed, the path must stay inside the copy
    open(os.path.join(root, "unlisted.wav"), "wb").write(b"x")
    assert avsync.media_path(jid, "unlisted.wav") is None                      # a file the job never copied


def test_audio_route_refuses_dotdot(w, srv):
    jid, root, outside = _job_with_file(w)
    pa, pb = srv
    assert req(pa, "GET", "/api/audio/%d/../outside.wav" % jid)[0] == 404
    assert req(pa, "GET", "/api/audio/%d//%s" % (jid, outside))[0] == 404
    assert req(pa, "GET", "/api/audio/%d/%%2e%%2e/outside.wav" % jid)[0] == 404


# ---- security-2 / security-5: page token, owner-only settings ----
def test_privileged_posts_need_the_page_token(w, srv, monkeypatch):
    monkeypatch.setattr(server, "PAGE_TOKEN", "tok123")
    pa, pb = srv
    code, body, _ = req(pa, "POST", "/api/settings", {"make_proxies": False})
    assert code == 403 and b"window" in body
    assert req(pa, "POST", "/api/group/make", {"name": "x"})[0] == 403
    assert req(pa, "POST", "/api/project/1/delete", {})[0] == 403
    ck = {"Cookie": "dit_page_%d=tok123" % pa}
    assert req(pa, "POST", "/api/settings", {"make_proxies": False}, ck)[0] == 200
    assert req(pa, "POST", "/api/settings", {"make_proxies": False}, {"Cookie": "dit_page_%d=wrong" % pa})[0] == 403
    assert req(pa, "POST", "/api/settings", {"make_proxies": False}, {"Cookie": "dit_page_1=tok123"})[0] == 403       # another port's cookie is not this server's
    assert req(pa, "POST", "/api/project", {"name": "2026-11-ACME-X", "client": "ACME"})[0] == 403                  # creating a project is the window's click too
    assert req(pa, "POST", "/api/project", {"name": "2026-11-ACME-X", "client": "ACME"}, ck)[0] == 200


def test_page_hands_out_the_token_on_loopback_only(w, srv, monkeypatch):
    monkeypatch.setattr(server, "PAGE_TOKEN", "tok123")
    pa, pb = srv
    assert "dit_page_%d=tok123" % pa in req(pa, "GET", "/")[2].get("Set-Cookie", "")
    assert "Set-Cookie" not in req(pb, "GET", "/")[2]
    assert "Set-Cookie" not in req(pa, "GET", "/api/state")[2]


def test_remote_actions_cannot_change_where_data_goes(w, srv):
    pa, pb = srv
    db.set_setting("remote_actions", True)
    code, body, _ = req(pb, "POST", "/api/settings", {"slate_ai_provider": "local", "slate_ai_base_url": "http://203.0.113.9:8080/v1"})
    assert code == 403 and b"slate_ai_base_url" in body          # the owner sentence still names the settings (2026-11-19: and no setting at all is changed over a network address, see the next lines)
    assert db.get_setting("slate_ai_provider") != "local"
    assert req(pb, "POST", "/api/settings", {"remote_actions": False})[0] == 403
    assert req(pb, "POST", "/api/settings", {"auto_open_day": False})[0] == 403          # not even an ordinary setting: settings are never changed from a phone
    assert req(pa, "POST", "/api/settings", {"slate_ai_base_url": "http://127.0.0.1:8080/v1"})[0] == 200


# ---- correctness-9: unknown setting names, whole body checked before any write ----
def test_settings_unknown_name_and_all_or_nothing(w, srv):
    pa, _ = srv
    code, body, _ = req(pa, "POST", "/api/settings", {"warn_free_gb": 20, "no_such_thing": 1})
    assert code == 400 and b"no_such_thing" in body and db.get_setting("warn_free_gb") == 0
    code, _b, _h = req(pa, "POST", "/api/settings", {"warn_free_gb": 20, "queue_parallel": 7})
    assert code == 400 and db.get_setting("warn_free_gb") == 0                          # the valid key was NOT saved
    assert req(pa, "POST", "/api/settings", {"warn_free_gb": 20})[0] == 200 and db.get_setting("warn_free_gb") == 20


# ---- correctness-8: plain messages ----
def test_reverify_and_missing_field_messages(w, srv):
    pa, _ = srv
    code, body, _ = req(pa, "POST", "/api/reverify", {})
    assert code == 400 and b"day_id" in body
    code, body, _ = req(pa, "POST", "/api/index/reindex", {})
    assert code == 400 and b"missing 'drive'" in body


# ---- security-3: footage over the tailnet ----
def test_tailnet_media_is_off_unless_switched_on(w, srv):
    pa, pb = srv
    for p in ("/api/clips/1~A%2FC.mp4/media", "/api/clips/1~A%2FC.mp4/frame?f=1&w=100", "/api/audio/1/A.wav"):
        code, body, _ = req(pb, "GET", p)
        assert code == 403 and b"tailnet" in body, p
        assert req(pa, "GET", p)[0] != 403, p                                            # this Mac itself is unaffected
    db.set_setting("tailnet_media", True)
    assert req(pb, "GET", "/api/audio/1/A.wav")[0] != 403


# ---- security-4: the join code is never sent ----
def test_join_exchange_does_not_carry_the_code(w):
    group.make_group("G", None)
    inv = group.invite("owner", 600, None)
    code = inv["code"]
    with pytest.raises(group.Refused):
        group.join_request(None, "u-1", "M1", code_id=group.code_id_of(code), proof="0" * 64)          # wrong proof
    r = group.join_request(None, "u-1", "M1", "100.64.0.2:2560", code_id=group.code_id_of(code), proof=group.join_proof(group.wrap_key_of(code), "u-1"))
    assert r["slot"] == 1
    k = group.unwrap(r["keys"]["0"], code)
    assert k == group._derive(group._get("secret"), 1, 0)
    with pytest.raises(ValueError):
        group.unwrap(r["keys"]["0"], group.code_id_of(code))
    assert True                                  # what travelled (the hash) does not open the keys
    inv2 = group.invite("owner", 600, None)
    with pytest.raises(group.Refused):
        group.join_request(None, "u-2", "M2", code_id=group.code_id_of(inv2["code"]), proof=group.join_proof(group.wrap_key_of(inv2["code"]), "someone-else"))        # a proof is bound to the uuid


def test_join_route_refuses_a_plain_code_and_non_http_keepers(w, srv):
    pa, _ = srv
    code, body, _ = req(pa, "POST", "/api/group/join-request", {"code": "AAAA", "uuid": "u"})
    assert code == 400 and b"never be sent" in body
    assert not server._keeper_addr_ok("file:///etc/hosts") and not server._keeper_addr_ok("ftp://192.168.1.2/")
    assert server._keeper_addr_ok("http://192.168.1.2:2560") and server._keeper_addr_ok("100.64.0.5:2560") and not server._keeper_addr_ok("http://8.8.8.8")


# ---- security-6 / security-9 ----
def test_claude_cli_read_is_scoped_to_scratch(w, tmp_path):
    seen = {}
    def fake(cmd, prompt, cwd, timeout):
        seen["cmd"] = cmd
        return json.dumps({"result": "{}"})
    orig = slateai.find_cli
    slateai.RUN_CLI = fake; slateai.find_cli = lambda p: "/bin/claude"
    try:
        slateai.ask_cli({"provider": "claude", "mode": "cli", "model": "", "base_url": ""}, "p", [], str(tmp_path))
    finally:
        slateai.RUN_CLI = None; slateai.find_cli = orig
    cmd = seen["cmd"]
    allow = cmd[cmd.index("--allowedTools") + 1]
    assert allow == "Read(/%s/**)" % os.path.realpath(str(tmp_path)) and allow.startswith("Read(//")


def test_keychain_script_keeps_the_key_off_argv():
    s = slateai.keychain_script("claude", "sk-abc123")
    assert s.startswith("add-generic-password ") and '-w "sk-abc123"' in s and s.endswith("\n")


# ---- security-8: decode cap ----
def test_decode_cap_answers_503_not_a_queue(w, srv):
    pa, pb = srv
    assert server._DECODE.acquire() and server._DECODE.acquire()
    try:
        code, body, _ = req(pa, "GET", "/api/clips/1~A%2FC.mp4/frame?f=1&w=100")
        assert code == 503 and b"busy" in body
    finally:
        server._DECODE.release(); server._DECODE.release()


# ---- security-10 ----
def test_export_open_refuses_programs(w, srv, tmp_path):
    pa, _ = srv
    f = tmp_path / "x.command"; f.write_text("#!/bin/sh\n")
    code, body, _ = req(pa, "POST", "/api/export/open", {"path": str(f)})
    assert code == 400


# ---- speed-6: gzip, ETag, keep-alive ----
def test_gzip_etag_and_keepalive(w, srv):
    pa, _ = srv
    code, body, h = req(pa, "GET", "/app.js", headers={"Accept-Encoding": "gzip"})
    assert code == 200 and h.get("Content-Encoding") == "gzip" and gzip.decompress(body) == open(os.path.join(server.UI, "app.js"), "rb").read()
    code, body, h2 = req(pa, "GET", "/app.js", headers={"If-None-Match": h["ETag"]})
    assert code == 304 and body == b""
    code, body, h3 = req(pa, "GET", "/app.js")
    assert code == 200 and "Content-Encoding" not in h3                              # plain for clients that do not ask
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", pa, timeout=10)
    for _ in range(3):                                                                 # three requests, ONE connection
        c.request("GET", "/api/health"); r = c.getresponse(); r.read(); assert r.status == 200
    c.close()


def test_unread_post_body_does_not_poison_the_connection(w, srv):
    import http.client
    pa, pb = srv
    c = http.client.HTTPConnection("127.0.0.1", pb, timeout=10)
    c.request("POST", "/api/project", body=json.dumps({"name": "x" * 50}), headers={"Content-Type": "application/json"})   # refused before the body is read
    r = c.getresponse(); r.read(); assert r.status == 403
    c.request("GET", "/api/health")                                                    # on the same socket: must be a clean new request
    r = c.getresponse(); r.read(); assert r.status == 200
    c.close()
