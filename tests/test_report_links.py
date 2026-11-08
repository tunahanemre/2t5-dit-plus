"""REPORT-LINKS: the report routes the report buttons and the native shell use."""
import hashlib, json, os, urllib.request, urllib.error
import pytest
from helpers_lite import lite  # noqa: F401
from dit import config, db
import server


def get(port, path):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=10) as x:
            return x.status, x.read(), dict(x.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


@pytest.fixture
def srv(lite):
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("P", "T", db.now()))
    base = os.path.join(config.DATA, "reports", "P", "card"); os.makedirs(base)
    ids = {}
    for fmt, body in (("json", b'{"a":1}'), ("html", b"<h1>x</h1>")):
        p = os.path.join(base, "job1_r1.%s" % fmt); open(p, "wb").write(body)
        ids[fmt] = db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES(?,?,?,?,?,?,?,?)", ("card", "job1", 1, fmt, p, hashlib.sha256(body).hexdigest(), db.now(), pid))
    out = os.path.join(lite.root, "outside.html"); open(out, "w").write("secret")                     # a row that points outside the reports folder
    ids["bad"] = db.run("INSERT INTO report(level,ref,rev,fmt,path,sha256,created,project_id) VALUES(?,?,?,?,?,?,?,?)", ("card", "bad", 1, "html", out, "0", db.now(), pid))
    a = server.serve("127.0.0.1", 0, server.Handler)
    yield a.server_address[1], ids
    a.shutdown()


def test_list_names_the_file_but_never_the_path(srv):
    port, ids = srv
    rows = json.loads(get(port, "/api/reports")[1])["reports"]
    assert {r["name"] for r in rows if r["ref"] == "job1"} == {"job1_r1.json", "job1_r1.html"}
    assert all("path" not in r for r in rows)


def test_download_flag_makes_a_browser_save_the_file(srv):
    port, ids = srv
    assert 'attachment; filename="job1_r1.json"' == get(port, "/api/report/%d?download=1" % ids["json"])[2]["Content-Disposition"]
    assert get(port, "/api/report/%d" % ids["json"])[2]["Content-Disposition"].startswith("inline")


def test_where_names_only_files_under_the_reports_folder(srv):
    port, ids = srv
    code, body, _ = get(port, "/api/report/%d/where" % ids["html"])
    d = json.loads(body)
    assert code == 200 and d["fmt"] == "html" and d["path"].endswith("job1_r1.html") and os.path.isfile(d["path"])
    assert get(port, "/api/report/%d/where" % ids["bad"])[0] == 403
    assert get(port, "/api/report/9999/where")[0] == 404


def test_the_native_shell_probe_is_an_empty_no_not_a_404(srv):
    """ui/links.js asks GET /_native/shell once per page load. Only the Mac app answers yes (X-DIT-Shell: 1); a plain browser must get a quiet 'no', not a 404 in its console."""
    port, _ids = srv
    code, body, headers = get(port, "/_native/shell")
    assert code == 204 and body == b"" and "X-DIT-Shell" not in headers
