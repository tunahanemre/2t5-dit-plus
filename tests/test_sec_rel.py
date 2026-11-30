"""Release-line security fixes (fix/rel-security): a paired Mac names files and rows, so nothing it sends may reach outside DATA/reports and DATA/thumbs; the node name
travels in an ASCII-safe header; the tailnet listener's /api/node/link answers a pinned set of fields; group input from a peer is validated.
In-process on private data folders (tests/test_dual_rules.py `macs`), plus two real server processes for the header and link tests. No live server, card or drive."""
import hashlib, json, os, sys, tempfile, shutil
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_dual_rules import macs, proj, serve_all          # noqa: F401  (macs is a fixture)
from test_dual import NodeProc, TOKEN, DEAD, link_up, in_sync
from helpers import Imgs, SANDBOX, wait_for, free_port
from dit import config, db, dual, group, repl

NO_UI = {"DIT_NO_GUI_OPEN": "1", "DIT_NO_MACOS_NOTIFY": "1"}


def _tree(root):
    out = []
    for d, ds, fs in os.walk(root):
        out += [os.path.join(d, x) for x in ds + fs]
    return sorted(out)


# ---------------------------------------------------------------------------------------------------------------------------------
# 1. the receive side writes only inside DATA/reports and DATA/thumbs
# ---------------------------------------------------------------------------------------------------------------------------------
def _hostile(macs):
    """-> (data dir, outside dir) of Mac A, with a symlink thumbs/esc -> outside and reports/ + thumbs/ present."""
    macs.a.use()
    outside = os.path.join(macs.root, "outside"); os.makedirs(outside)
    os.makedirs(os.path.join(config.DATA, "thumbs"), exist_ok=True)
    os.symlink(outside, os.path.join(config.DATA, "thumbs", "esc"))
    return config.DATA, outside


BAD_RELS = ["../x", "../outside/x.txt", "/abs/x", "reports/../../x", "reports/a/../../../x", "thumbs/esc/x.jpg", "reports/_deleted/x", "reports/_deleted/2026-11-09/x.pdf",
            "", "reports", "reports/", "reports//x", "etc/passwd", "logs/audit.jsonl", "dit.db", "reports/a\x00b", "thumbs/./../x"]


@pytest.mark.parametrize("rel", BAD_RELS)
def test_safe_dest_refuses(macs, rel):
    _hostile(macs)
    with pytest.raises(ValueError):
        dual._safe_dest(rel)


def test_safe_dest_refuses_absolute_path_into_a_card(macs):
    _hostile(macs)
    with pytest.raises(ValueError):
        dual._safe_dest(os.path.join(macs.root, "outside", "card-file.mov"))


def test_safe_dest_accepts_reports_and_thumbs_and_refuses_symlinked_files(macs):
    data, outside = _hostile(macs)
    assert dual._safe_dest("reports/a/b.pdf") == os.path.join(os.path.realpath(data), "reports", "a", "b.pdf")
    assert dual._safe_dest("thumbs/12/x.jpg").endswith(os.path.join("thumbs", "12", "x.jpg"))
    os.makedirs(os.path.join(data, "reports"), exist_ok=True)
    os.symlink(os.path.join(outside, "t.pdf"), os.path.join(data, "reports", "link.pdf"))
    with pytest.raises(ValueError):
        dual._safe_dest("reports/link.pdf")                               # the file itself is a symlink
    os.symlink(os.path.join(outside, "p"), os.path.join(data, "reports", "other.pdf.partial"))
    with pytest.raises(ValueError):
        dual._safe_dest("reports/other.pdf")                              # its .partial is a symlink


def _fake_peer(monkeypatch, payload, size=None, sha=None):
    calls = []

    def fake(base, p, params=None, timeout=6, method="GET", body=None, raw=False):
        calls.append((p, params))
        if p.endswith("filemeta"):
            return 200, {"size": len(payload) if size is None else size, "sha256": sha or hashlib.sha256(payload).hexdigest()}, {}
        return 200, payload, {}
    monkeypatch.setattr(dual, "_call", fake)
    return calls


@pytest.mark.parametrize("rel", ["../outside/pwn.txt", "REL-ABS", "reports/../../outside/pwn.txt", "thumbs/esc/pwn.jpg", "reports/_deleted/pwn.pdf"])
def test_fetch_file_refuses_hostile_names_and_creates_nothing(macs, monkeypatch, rel):
    data, outside = _hostile(macs)
    if rel == "REL-ABS":
        rel = os.path.join(outside, "pwn.txt")
    payload = b"PWNED-by-peer\n"
    calls = _fake_peer(monkeypatch, payload)
    before_out, before_data = _tree(outside), _tree(data)
    with pytest.raises(ValueError):
        dual.NodeSync.fetch_file(None, "http://peer", rel, hashlib.sha256(payload).hexdigest())
    assert _tree(outside) == before_out and _tree(data) == before_data            # nothing created anywhere (no file, no .partial, no folder)
    assert not any(p.endswith("/file") for p, _ in calls)                          # and no byte was even asked for


def test_fetch_file_refuses_an_oversize_file(macs, monkeypatch):
    data, outside = _hostile(macs)
    monkeypatch.setattr(dual, "MAX_REPL_FILE", 1000)
    payload = b"x" * 2000
    calls = _fake_peer(monkeypatch, payload)
    before = _tree(data)
    with pytest.raises(ValueError):
        dual.NodeSync.fetch_file(None, "http://peer", "reports/big.pdf", None)
    assert _tree(data) == before and not any(p.endswith("/file") for p, _ in calls)
    for bad in (-1, True, "9", None, 1.5):                                         # a size that is not a plain count is refused too
        _fake_peer(monkeypatch, payload, size=bad)
        with pytest.raises(ValueError):
            dual.NodeSync.fetch_file(None, "http://peer", "reports/odd.pdf", None)
    assert _tree(data) == before


def test_fetch_file_a_peer_cannot_write_past_its_announced_size(macs, monkeypatch):
    data, _ = _hostile(macs)
    payload = b"abcdef"
    _fake_peer(monkeypatch, b"abcdef-and-a-lot-more-than-announced", size=len(payload), sha=hashlib.sha256(payload).hexdigest())
    dual.NodeSync.fetch_file(None, "http://peer", "reports/cut.pdf", None)
    assert open(os.path.join(data, "reports", "cut.pdf"), "rb").read() == payload


def test_fetch_file_a_legitimate_report_still_syncs_and_is_checked(macs, monkeypatch):
    data, _ = _hostile(macs)
    payload = b"%PDF-1.4 a real report\n" * 50
    _fake_peer(monkeypatch, payload)
    dual.NodeSync.fetch_file(None, "http://peer", "reports/a/b.pdf", hashlib.sha256(payload).hexdigest())
    got = os.path.join(data, "reports", "a", "b.pdf")
    assert open(got, "rb").read() == payload and not os.path.exists(got + ".partial")
    dual.NodeSync.fetch_file(None, "http://peer", "thumbs/7/t.jpg", None)         # a thumbnail, no row checksum
    assert os.path.isfile(os.path.join(data, "thumbs", "7", "t.jpg"))
    _fake_peer(monkeypatch, payload, sha="0" * 64)
    with pytest.raises(ValueError, match="sha256"):
        dual.NodeSync.fetch_file(None, "http://peer", "reports/c.pdf", None)      # the sha check is intact
    assert not os.path.exists(os.path.join(data, "reports", "c.pdf"))


def test_legitimate_layouts_still_sync_symlinked_data_root_and_linked_report_folder(macs, monkeypatch):
    """A DATA folder reached through a symlink (as /tmp -> /private/tmp or a moved volume), and reports/ itself linked to another disk, are the OWNER's layout: files still arrive.
    The hostile cases stay refused in the same layouts."""
    real = os.path.join(macs.root, "realdata"); os.makedirs(os.path.join(real, "reports")); os.makedirs(os.path.join(real, "thumbs"))
    elsewhere = os.path.join(macs.root, "bigdisk-reports"); os.makedirs(elsewhere)
    os.rmdir(os.path.join(real, "reports")); os.symlink(elsewhere, os.path.join(real, "reports"))
    link = os.path.join(macs.root, "datalink"); os.symlink(real, link)
    macs.a.use()
    monkeypatch.setattr(config, "DATA", link)
    payload = b"report body\n" * 20
    _fake_peer(monkeypatch, payload)
    rel = "reports/2026-11-TEST-DIT/card/A01_r1.html"                              # the shape reports.py writes: reports/<project>/<level>/<ref>_r<rev>.<fmt>
    dual.NodeSync.fetch_file(None, "http://peer", rel, hashlib.sha256(payload).hexdigest())
    assert open(os.path.join(elsewhere, "2026-11-TEST-DIT", "card", "A01_r1.html"), "rb").read() == payload
    dual.NodeSync.fetch_file(None, "http://peer", "thumbs/1099511627777/C0001.jpg", None)
    assert os.path.isfile(os.path.join(real, "thumbs", "1099511627777", "C0001.jpg"))
    assert dual._peer_dest(rel, {"refused": 0}) == os.path.join(link, rel)         # stored the way the page and sync_files read it back
    assert os.path.relpath(dual._peer_dest(rel, {"refused": 0}), link) == rel
    for bad in ("../x", "reports/../x"):
        with pytest.raises(ValueError):
            dual._safe_dest(bad)
    os.symlink(macs.root, os.path.join(elsewhere, "esc"))
    with pytest.raises(ValueError):
        dual._safe_dest("reports/esc/x.pdf")                                      # a link below reports/ that leaves it is still refused


def _peer_report_item(macs, ext_rel):
    """A report row as Mac B serves it, with its _rel replaced."""
    macs.b.use()
    pid = proj("P-SEC")
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-07"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created) VALUES(?,?,?,?)", (pid, did, "done", db.now()))
    rp = os.path.join(macs.b.data, "reports", "r1.html"); open(rp, "w").write("x")
    db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id,rslot) VALUES(?,?,?,?,?,?,?,?,1)", ("job", str(jid), 1, "html", rp, "00", db.now(), pid))
    db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?)", (jid, "A001/C001.MOV", json.dumps({"technical": {}, "user": {}}), os.path.join(macs.b.data, "thumbs", "t.jpg")))
    items = serve_all()
    for it in items:
        if it["tbl"] in ("report", "clip"):
            it["row"]["_rel"] = ext_rel
    return items


@pytest.mark.parametrize("rel", ["../outside/x", "/etc/hosts", "reports/../../x", "thumbs/esc/x.jpg", "reports/_deleted/x"])
def test_apply_items_counts_a_hostile_path_refused_and_keeps_no_path(macs, rel):
    items = _peer_report_item(macs, rel)
    data, outside = _hostile(macs)
    cnt, _ = dual.apply_items(items, 1, dual.now_utc())
    assert cnt["refused"] >= 2                                                      # the report row and the clip thumbnail
    assert db.one("SELECT path FROM report")["path"] == ""
    assert db.one("SELECT thumb FROM clip")["thumb"] is None
    assert _tree(outside) == []


def test_apply_items_keeps_a_legitimate_path(macs):
    items = _peer_report_item(macs, "reports/ok.html")
    for it in items:
        if it["tbl"] == "clip":
            it["row"]["_rel"] = "thumbs/1/t.jpg"
    _hostile(macs)
    cnt, _ = dual.apply_items(items, 1, dual.now_utc())
    assert cnt["refused"] == 0
    assert db.one("SELECT path FROM report")["path"] == os.path.join(config.DATA, "reports/ok.html")
    assert db.one("SELECT thumb FROM clip")["thumb"] == os.path.join(config.DATA, "thumbs/1/t.jpg")


def test_the_replica_path_has_the_same_guard(macs, monkeypatch):
    """dit/repl.py (primary -> replica) took the same peer-named _rel; it uses the same check."""
    data, outside = _hostile(macs)
    assert repl._peer_path("../outside/x") is None and repl._peer_path("/abs/x") is None and repl._peer_path("reports/_deleted/x") is None
    assert repl._peer_path("reports/a.pdf") == os.path.join(config.DATA, "reports/a.pdf")
    payload = b"hello"
    r = repl.Replicator.__new__(repl.Replicator) if hasattr(repl, "Replicator") else None
    if r is not None:
        r.peer = {}
        monkeypatch.setattr(repl, "peer_call", lambda *a, **k: (200, payload, {}))
        for rel in ("../outside/pwn", "thumbs/esc/pwn.jpg"):
            with pytest.raises(ValueError):
                repl.Replicator.fetch_file(r, rel, None)
        assert _tree(outside) == []


# ---------------------------------------------------------------------------------------------------------------------------------
# 2. the node name travels ASCII-safe
# ---------------------------------------------------------------------------------------------------------------------------------
NAMES = ["The maintainer’s MacBook Pro", "Işık Mac", "Studio \U0001F3AC"]


def test_name_header_round_trip_and_old_raw_form():
    for n in NAMES + ["plain", "Tuna's Mac", "", "100% done", "a b&c=d"]:
        v = dual.enc_name(n)
        v.encode("ascii")                                                          # http.client puts headers through latin-1: ASCII is always safe
        assert dual.dec_name(v) == n
    assert dual.dec_name("Old raw Mac") == "Old raw Mac"                          # an older peer sends the name as it is
    assert dual.dec_name("café Mac") == "café Mac"                       # latin-1 raw form (what an older peer could send)
    assert dual.dec_name(None) is None
    assert dual.dec_name("pct:%FF%FE") is not None                                # broken bytes never raise


@pytest.mark.parametrize("name", NAMES)
def test_two_nodes_sync_with_a_non_latin1_name(name, tmp_path):
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="secnm-", dir=SANDBOX)
    imgs = {0: Imgs(os.path.join(root, "i0")), 1: Imgs(os.path.join(root, "i1"))}
    ports = {0: free_port(), 1: free_port()}
    a = NodeProc(root, "na", 0, ports[0], imgs[0].vols, extra={"DIT_NODE_NAME": name, **NO_UI})
    b = NodeProc(root, "nb", 1, ports[1], imgs[1].vols, extra={"DIT_NODE_NAME": "Mini", **NO_UI})
    try:
        a.start(); b.start()
        for n in (a, b):
            n.post("/api/settings", {"assets_url": "http://127.0.0.1:9"})
        a.restart(ports[1]); b.restart(ports[0])
        wait_for(lambda: a.link().get("state") == "synced" and b.link().get("state") == "synced", 60, step=0.5, what="synced")
        pa = a.post("/api/project", {"name": "2026-11-NAME-A", "client": "X"})[1]["id"]
        wait_for(lambda: pa in {p["id"] for p in b.get("/api/projects")[1]["projects"]}, 40, what="b sees a's project")
        assert b.link()["peer"] == name                                            # the name shows correctly on the other side (status body)
        assert b.rows("SELECT v FROM node_meta WHERE k='peer_name:0'")[0]["v"] == name       # and the one noted from the header
        assert a.link()["peer"] == "Mini"
    finally:
        a.kill(); b.kill()
        for i in imgs.values():
            i.cleanup()
        shutil.rmtree(root, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------------------------
# 3. /api/node/link is served unauthenticated on the tailnet listener: its fields are pinned
# ---------------------------------------------------------------------------------------------------------------------------------
# RULE for anything new that lists members / a roster (fix/rel-icons members[], any peer or Tailscale list): put it on LOOPBACK only (`if h.read_only: return 403`) or behind
# `_nauth(h)`. The tailnet listener (class RO) answers /api/node/link, /api/health and the read routes with NO node auth: never add urls, uuids, hwids, keys or a members[] to them.
LINK_BASE = {"applied_rows", "files_pending", "first_fail", "held", "home", "last_apply", "last_ok", "left", "mode", "node", "peer", "reason", "recovering", "recovery", "role", "skew_s",
             "slot", "slot_choice", "state", "synced_at", "text", "tone"}          # exactly what a synced node answers today
LINK_OPTIONAL = {"mesh", "refused_rows", "refused_at"}                              # appear only in a mesh / after refused rows
LINK_ALLOWED = LINK_BASE | LINK_OPTIONAL
LINK_FORBIDDEN = {"secret", "prev_secret", "key", "keys", "token", "members", "uuid", "hwid", "url", "urls", "peer_url", "addr", "code", "pairkey"}


def test_node_link_on_the_tailnet_listener_returns_only_the_pinned_fields(tmp_path):
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="seclink-", dir=SANDBOX)
    imgs = {0: Imgs(os.path.join(root, "i0")), 1: Imgs(os.path.join(root, "i1"))}
    ports = {0: free_port(), 1: free_port()}
    a = NodeProc(root, "na", 0, ports[0], imgs[0].vols, extra=dict(NO_UI))
    b = NodeProc(root, "nb", 1, ports[1], imgs[1].vols, extra=dict(NO_UI))
    try:
        a.start(); b.start()
        a.restart(ports[1]); b.restart(ports[0])
        wait_for(lambda: a.link().get("state") == "synced", 60, step=0.5, what="synced")
        seen = set()
        for n in (a, b):
            link = n.link()
            seen |= set(link)
            assert not (set(link) & LINK_FORBIDDEN), set(link) & LINK_FORBIDDEN
            assert set(link) <= LINK_ALLOWED, "new field on the unauthenticated /api/node/link: %s (see the rule above)" % sorted(set(link) - LINK_ALLOWED)
            flat = json.dumps(link)
            assert TOKEN not in flat
        for n in (a, b):                                                           # the exact set of a synced node (a change must be a decision, not an accident)
            assert set(n.link()) - LINK_OPTIONAL == LINK_BASE, set(n.link()) ^ LINK_BASE
    finally:
        a.kill(); b.kill()
        for i in imgs.values():
            i.cleanup()
        shutil.rmtree(root, ignore_errors=True)


def test_node_link_route_is_the_plain_link_info_and_new_member_routes_are_not_open():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server.py")).read()
    i = src.index('@route("GET", "/api/node/link")')
    assert src[i:i + 140].split("\n")[1].strip() == "def _nlink(q, body, h): return dual.link_info(HUB)"


# ---------------------------------------------------------------------------------------------------------------------------------
# 4. group.py input validation
# ---------------------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def gdb(w):
    group.start_single()
    group.make_group("MacBook", "100.64.0.1:2560")
    return w


@pytest.mark.parametrize("bad", [-1, 2 ** 22, 2 ** 62, 10 ** 30, "1", "0", 1.0, 1.5, True, False, [1], {"a": 1}, float("nan")])
def test_join_request_rejects_a_bad_want_slot_cleanly_and_keeps_the_code(gdb, bad):
    code = group.invite("owner", 600, "100.64.0.1:2560")["code"]
    with pytest.raises(group.Refused, match="slot"):
        group.join_request(code, "uuid-%r" % (bad,), "Mac", "100.64.0.2:2560", want_slot=bad)
    assert db.one("SELECT used_at FROM grp_code")["used_at"] is None              # the code was not burned by a bad request
    assert group.join_request(code, "uuid-ok", "Mac", "100.64.0.2:2560", want_slot=None)["slot"] == 1


@pytest.mark.parametrize("bad", ["http://evil.example.com:2560", "8.8.8.8:2560", "javascript:alert(1)", "http://100.64.0.2", "https://100.64.0.2:2560", "", 5])
def test_join_request_refuses_a_bad_joiner_url_and_keeps_the_code(gdb, bad):
    code = group.invite("owner", 600, "100.64.0.1:2560")["code"]
    with pytest.raises(group.Refused, match="address"):
        group.join_request(code, "uuid-u", "Mac", bad)
    assert db.one("SELECT used_at FROM grp_code")["used_at"] is None
    assert db.one("SELECT COUNT(*) n FROM grp_member")["n"] == 1                   # no member was added
    assert group.join_request(code, "uuid-ok", "Mac", "100.64.0.2:2560")["slot"] == 1
    assert group.join_request(group.invite()["code"], "uuid-none", "Mac2", None)["slot"] == 2      # no address at all is still allowed


@pytest.mark.parametrize("good", [0 + 5, 2 ** 22 - 1])
def test_join_request_accepts_an_int_in_range(gdb, good):
    code = group.invite("owner", 600, "100.64.0.1:2560")["code"]
    assert group.join_request(code, "uuid-g", "Mac", "100.64.0.2:2560", want_slot=good)["slot"] == good


@pytest.mark.parametrize("url,ok", [
    ("100.64.0.2:2560", True), ("http://100.64.0.103:2560", True), ("http://100.127.255.254:2560/", True), ("http://192.168.1.20:2560", True), ("http://10.0.0.5:2560", True),
    ("http://172.16.4.4:2560", True), ("http://127.0.0.1:2560", True), ("http://mac-mini:2560", False), ("http://mini.local:2560", False), ("http://mini.tailnet-example.ts.net:2560", True),
    ("http://evil.example.com:2560", False), ("http://8.8.8.8:2560", False), ("http://100.128.0.1:2560", False), ("http://1.2.3.4:80", False),
    ("https://100.64.0.2:2560", False), ("ftp://100.64.0.2:2560", False), ("file:///etc/passwd", False), ("javascript:alert(1)", False),
    ("http://100.64.0.2", False), ("http://100.64.0.2:abc", False), ("http://100.64.0.2:99999", False), ("http://100.64.0.2:0", False),
    ("http://user:pw@100.64.0.2:2560", False), ("http://100.64.0.2:2560/path?x=1", False), ("http://evil.com#@100.64.0.2:2560", False), ("", False), (None, False), (5, False), ("http://", False),
])
def test_member_url_ok(url, ok):
    assert group.member_url_ok(url) is ok


def test_merge_members_drops_a_bad_url_and_keeps_the_member(gdb):
    p = {"keeper_slot": 0, "members": [
        {"slot": 1, "uuid": "u1", "name": "Mini", "url": "http://evil.example.com:2560"},
        {"slot": 2, "uuid": "u2", "name": "Air", "url": "100.64.0.9:2560"},
        {"slot": 3, "uuid": "u3", "name": "Odd", "url": "javascript:alert(1)"}]}
    group.merge_members(p, 0)
    m = {r["slot"]: r for r in db.q("SELECT * FROM grp_member")}
    assert m[1]["name"] == "Mini" and not m[1]["url"]                              # kept, address dropped
    assert m[2]["url"] == "100.64.0.9:2560"
    assert m[3]["name"] == "Odd" and not m[3]["url"]
    # an address for a known member cannot be replaced by a bad one either
    group.merge_members({"keeper_slot": 0, "members": [{"slot": 2, "uuid": "u2", "url": "http://evil.example.com:2560"}]}, 2)
    assert db.one("SELECT url FROM grp_member WHERE slot=2")["url"] == "100.64.0.9:2560"
    group.merge_members({"keeper_slot": 0, "members": [{"slot": 2, "uuid": "u2", "url": "http://100.64.0.10:2560"}]}, 2)
    assert db.one("SELECT url FROM grp_member WHERE slot=2")["url"] == "http://100.64.0.10:2560"
