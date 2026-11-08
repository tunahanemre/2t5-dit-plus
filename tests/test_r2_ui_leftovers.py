"""R2 UI leftovers: the close-day refusal can be overruled with force, report logos are uploaded (not typed), the earlier-versions route, bars carry a role."""
import base64, json, os, re, urllib.request, urllib.error
import pytest
from conftest import new_project
from dit import db, projects, logos
import server
from test_http import req, srv  # noqa: F401  (the fixture)

UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ui")
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def b64(raw): return base64.b64encode(raw).decode()


def test_logo_upload_checks_the_content_lists_and_takes_off(w, srv):
    pa, pb = srv
    code, body, _ = req(pa, "POST", "/api/report/logo", {"name": "My Logo.png", "data": b64(PNG)})
    j = json.loads(body); assert code == 200 and len(j["logos"]) == 1 and j["logos"][0]["found"]
    p = j["logos"][0]["path"]
    assert p.startswith(os.path.join(server.config.DATA, "report-logos")) and p.endswith(".png") and os.path.getsize(p) == len(PNG)
    assert db.get_setting("report_header")["logos"] == [p]                         # the reports read this list
    assert len(json.loads(req(pa, "POST", "/api/report/logo", {"name": "again.png", "data": b64(PNG)})[1])["logos"]) == 1      # same picture = same file, listed once
    assert json.loads(req(pa, "GET", "/api/report/logos")[1])["logos"][0]["path"] == p
    # wrong type, named like an image: refused by content
    for bad, why in ((b"MZ not a picture", "PNG, JPG or SVG"), (b"<svg xmlns='x'><script>1</script></svg>", "PNG, JPG or SVG"), (b"", "no picture")):
        code, body, _ = req(pa, "POST", "/api/report/logo", {"name": "x.png", "data": b64(bad)}); assert code == 400 and why in json.loads(body)["error"], (bad, body)
    code, body, _ = req(pa, "POST", "/api/report/logo", {"name": "big.png", "data": b64(PNG + b"\0" * 2_000_000)}); assert code == 400 and "under 2 MB" in json.loads(body)["error"]
    assert req(pa, "POST", "/api/report/logo", {"name": "x.png", "data": "!!not base64!!"})[0] == 400
    svg = b"<svg xmlns='http://www.w3.org/2000/svg' width='1' height='1'/>"
    assert req(pa, "POST", "/api/report/logo", {"name": "v.svg", "data": b64(svg)})[0] == 200
    # taking one off changes the list only; the picture file stays
    code, body, _ = req(pa, "POST", "/api/report/logo/drop", {"path": p}); assert code == 200 and len(json.loads(body)["logos"]) == 1 and os.path.isfile(p)
    assert req(pa, "POST", "/api/report/logo/drop", {"path": "/etc/passwd"})[0] == 400
    # the tailnet (read only) listener cannot add or drop
    assert req(pb, "POST", "/api/report/logo", {"name": "x.png", "data": b64(PNG)})[0] in (403, 404)


def test_logo_reaches_the_report_header(w, srv):
    from dit import reports2
    pid = new_project(w)
    req(srv[0], "POST", "/api/report/logo", {"name": "l.png", "data": b64(PNG)})
    assert reports2.header(pid)["logos"][0].startswith("data:image/png;base64,")


def test_close_day_refusal_can_be_overruled(w, srv):
    pa, _ = srv
    pid = new_project(w); did = projects.add_day(pid, None, "")
    jobs_cols = [r["name"] for r in db.q("PRAGMA table_info(job)")]
    if "day_id" not in jobs_cols:
        pytest.skip("job table has no day_id")
    cols = [r["name"] for r in db.q("PRAGMA table_info(job)") if r["notnull"] and r["dflt_value"] is None and r["pk"] == 0]
    vals = {"day_id": did, "state": "copying"}
    for c in cols:
        vals.setdefault(c, 0 if c in ("total_bytes", "total_files") else "x")
    db.run("INSERT INTO job(%s) VALUES(%s)" % (",".join(vals), ",".join("?" * len(vals))), tuple(vals.values()))
    code, body, _ = req(pa, "POST", "/api/day/close", {"id": did})
    j = json.loads(body); assert code == 400 and j["can_force"] is True and "close the day anyway" in j["error"]
    code, body, _ = req(pa, "POST", "/api/day/close", {"id": did, "force": True})
    assert code == 200 and json.loads(body)["ok"] is True
    assert req(pa, "POST", "/api/day/close", {"id": 99999})[0] == 400
    assert "can_force" not in json.loads(req(pa, "POST", "/api/day/close", {"id": 99999})[1])        # only the refusal that can be overruled says so


def test_earlier_versions_route_is_empty_on_a_single_mac(w, srv):
    pid = new_project(w)
    code, body, _ = req(srv[0], "GET", "/api/project/%d/earlier" % pid)
    assert code == 200 and json.loads(body) == {"versions": []}


def test_every_progress_bar_in_the_page_scripts_has_a_role():
    """Every `class="bar` element written by a page script carries role=progressbar (its own attributes, or the barA / bar helpers)."""
    bad = []
    for f in sorted(os.listdir(UI)):
        if not f.endswith(".js"): continue
        for n, line in enumerate(open(os.path.join(UI, f), encoding="utf-8"), 1):
            for m in re.finditer(r'class="bar[ "].*?<i', line):
                if "role=\"progressbar\"" not in m.group(0) and "barA(" not in m.group(0): bad.append("%s:%d" % (f, n))
    assert not bad, bad


def test_live_pulse_keeps_going_and_stops_only_for_power_saver_or_reduced_motion():
    css = "".join(open(os.path.join(UI, f), encoding="utf-8").read() for f in os.listdir(UI) if f.endswith(".css"))
    assert "animation:pl 1.6s ease-in-out infinite" in css and "ease-in-out 8}" not in css
    assert re.search(r"@keyframes pl\{50%\{opacity:\.25\}\}", css)                       # opacity only
    assert "html.powersaver .pulse i,html.powersaver .live i" in css and "prefers-reduced-motion:reduce){*,*::before,*::after{transition:none!important;animation:none!important" in css
