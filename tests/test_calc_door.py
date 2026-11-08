"""The calculator door: HTTP API on a real server process and bin/dit-calc (no server) must give the SAME numbers as the library functions the page uses."""
import json, os, shutil, subprocess, sys, tempfile
import pytest
from helpers import SANDBOX
from test_dual import NodeProc, free_port, HERE
sys.path.insert(0, HERE)
from dit import calc


@pytest.fixture(scope="module")
def srv():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="door-", dir=SANDBOX)
    vols = os.path.join(root, "vols"); os.makedirs(vols)
    n = NodeProc(root, "solo", 0, free_port(), vols)
    n.start()
    yield n
    n.kill()
    shutil.rmtree(root, ignore_errors=True)


def cli(*a):
    r = subprocess.run([sys.executable, os.path.join(HERE, "bin", "dit-calc"), "--json", *a], capture_output=True, text=True)
    return r.returncode, (json.loads(r.stdout) if r.stdout.strip() else None), r.stderr


def test_rate_is_the_same_in_the_api_the_cli_and_the_library(srv):
    q = "camera=Apple&codec=prores&setting=422%20hq&res=2048x1152&fps=24"
    code, api, _ = srv.get("/api/calc/rate?" + q)
    rc, c, _ = cli("rate", "--camera", "Apple", "--codec", "prores", "--setting", "422 hq", "--res", "2048x1152", "--fps", "24")
    lib = calc.rate("Apple", "prores", "2048x1152", 24, "422 hq")
    assert code == 200 and rc == 0
    for k in ("mbps", "MB_s", "GB_min", "GB_hour", "method", "verified", "source", "rank", "id"):
        assert api[k] == c[k] == lib[k], k
    assert api["method"] == "estimated" and api["verified"] is False


def test_plan_is_the_same_in_the_api_the_cli_and_the_library(srv):
    body = {"cameras": [{"label": "A", "entry": "apple-prores-422-hq-1080p2997", "audio_ch": 2, "hours": 2}, {"label": "B", "entry": "apple-prores-422-1080p2997", "hours": 1}],
            "hours_per_day": 1, "days": 2, "card_gb": 256, "copies": 3, "drive_mbs": 350}
    code, api, _ = srv.post("/api/calc/plan", body)
    rc, c, _ = cli("plan", "--cam", "A:apple-prores-422-hq-1080p2997:::2:2", "--cam", "B:apple-prores-422-1080p2997:::::1", "--days", "2", "--card", "256", "--copies", "3", "--drive-mbs", "350")
    lib = calc.plan(body["cameras"], hours_per_day=1, card_gb=256, copies=3, drive_mbs=350, days=2)
    assert code == 200 and rc == 0
    for k in ("total_GB_min", "total_GB_hour", "total_GB_day", "total_GB_shoot", "space_needed_GB", "offload_minutes_day"):
        assert api[k] == c[k] == lib[k], k
    assert [x["GB_min"] for x in api["cameras"]] == [x["GB_min"] for x in c["cameras"]] == [x["GB_min"] for x in lib["cameras"]]


def test_check_endpoint_and_cli_flag_the_same_mismatch(srv, tmp_path):
    tech = {"fps": 23.976, "width": 3840, "height": 2160, "codec": "prores", "profile": "HQ"}
    code, api, _ = srv.post("/api/calc/check", {"tech": tech, "expected": {"codec": "ProRes 422 HQ", "fps": 25}, "label": "Cam B clip 012"})
    (tmp_path / "t.json").write_text(json.dumps(tech)); (tmp_path / "e.json").write_text(json.dumps({"codec": "ProRes 422 HQ", "fps": 25}))
    rc, c, _ = cli("check", "--expect", str(tmp_path / "e.json"), "--tech", str(tmp_path / "t.json"), "--label", "Cam B clip 012")
    assert code == 200 and api["flags"] == c["flags"] == ["Cam B clip 012: 23.976 fps, expected 25"]


def test_library_cameras_formats_and_a_refusal(srv):
    assert srv.get("/api/calc/library")[1]["entries"]
    makers = {c["maker"] for c in srv.get("/api/calc/cameras")[1]["cameras"]}
    assert {"Apple", "ARRI", "RED"} <= makers
    api_f = srv.get("/api/calc/formats?camera=ARRI%20ALEXA%2035")[1]["formats"]
    assert api_f and len(api_f) == len(cli("formats", "--camera", "ARRI ALEXA 35")[1]) == len(calc.formats("ARRI ALEXA 35"))
    assert srv.get("/api/calc/rate?camera=nothing")[0] == 400
    rc, _, err = cli("rate", "--camera", "nothing")
    assert rc == 2 and "refused" in err
