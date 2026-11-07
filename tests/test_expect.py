"""Calculator wiring: expected settings per project / day / camera, the automatic info-only check on every clip, predicted vs actual GB per minute."""
import json, pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, expect, calc, cameras


def test_default_is_25_fps_and_levels_override(w):
    pid = new_project(w)
    cam = w.cams["Cam A"]
    day = projects.add_day(pid, None, "")
    assert expect.effective(pid, day, cam) == {"fps": 25}
    expect.set_("project", pid, {"fps": 24, "codec": "prores"})
    expect.set_("day", day, {"fps": 30})
    expect.set_("camera", cam, {"w": 1920, "h": 1080})
    eff = expect.effective(pid, day, cam)
    assert eff == {"fps": 30, "codec": "prores", "w": 1920, "h": 1080}               # camera > day > project > default
    assert expect.get("project", pid) == {"fps": 24, "codec": "prores"}
    with pytest.raises(ValueError):
        expect.set_("camera", cam, {"bogus": 1})
    expect.set_("camera", cam, {})
    assert expect.get("camera", cam) == {}


def test_predicted_vs_actual_and_card_minutes():
    pred = expect.predicted({"mbps": 120.0, "audio_ch": 0})
    assert pred["GB_min"] == 0.9                                                       # 120 Mbit/s * 60 / 8 / 1000
    chk = expect.check_clip({"duration": 60.0, "fps": 25, "width": 1920, "height": 1080}, 1_080_000_000, {"fps": 25}, pred)
    assert chk["actual"]["GB_min"] == 1.08 and chk["delta_pct"] == 20.0 and chk["flags"] == []
    cm = expect.card_minutes(0.9)
    assert cm["512"] == round(512 * 0.95 / 0.9, 1) and set(cm) == {"64", "128", "256", "512", "1024", "2048"}


def test_phone_and_action_cam_checks():
    tech = {"fps": 30.0, "vfr": True, "transfer": "arib-std-b67", "bit_depth": 10, "make": "Apple", "width": 3840, "height": 2160}
    f = calc.check_settings(tech, {"fps": 25, "transfer": "sdr", "bit_depth": 10, "make": "Apple"})
    assert any("30 fps, expected 25" in x for x in f) and any("variable frame rate" in x for x in f) and any("colour transfer" in x for x in f)
    assert calc.check_settings({**tech, "fps": 25.0, "vfr": False}, {"fps": 25, "transfer": "hlg", "make": "apple"}) == []


def test_iphone_16_pro_to_18_pro_max_in_the_catalogue():
    ids = {c["id"] for c in cameras.CATALOGUE}
    assert {"iphone-16-pro", "iphone-16-pro-max", "iphone-17-pro", "iphone-17-pro-max", "iphone-18-pro", "iphone-18-pro-max"} <= ids
    assert cameras.by_id("iphone-18-pro-max")["rule"] == "phone"
    assert cameras.by_id("iphone-18-pro")["ev"]["cards"] == "unverified"          # no sample file seen, nothing claimed


def test_every_offloaded_clip_is_checked_and_totalled(w):
    pid = new_project(w)
    cam = w.cams["Cam A"]
    expect.set_("project", pid, {"fps": 25})
    expect.set_("camera", cam, {"w": 1920, "h": 1080, "mbps": 100})               # the card holds 320x180: the check must say so, and only say so
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    name = card(w, "CAMA_A001")
    projects.add_card(w.pid, cam, "A01", "Ayse", volume_name="CAMA_A001")
    plug(w, name)
    wait_for(lambda: db.one("SELECT 1 FROM job WHERE state='done'"), 180, what="job")
    wait_for(lambda: db.one("SELECT 1 FROM clip WHERE meta_json LIKE '%checks%'"), 60, what="checks")
    rec = json.loads(db.one("SELECT meta_json FROM clip WHERE meta_json LIKE '%\"checks\"%' LIMIT 1")["meta_json"])
    chk = rec["checks"]
    assert any("320x180, expected 1920x1080" in f for f in chk["flags"]) and not any("fps" in f for f in chk["flags"])
    assert chk["predicted"]["GB_min"] == 0.75 and chk["actual"]["GB_min"] > 0
    assert rec["technical"]["bitrate_mbps"] and rec["technical"]["gb_per_min"]
    assert db.one("SELECT 1 FROM alert WHERE kind='settings_check' AND level='info'")                       # shown, never blocking
    assert db.one("SELECT unsafe FROM job")["unsafe"] == 0
    run = expect.running(pid)
    c = run["cameras"][0]
    assert c["clips"] >= 3 and c["predicted_GB_min"] == 0.75 and c["actual_GB_min"] and run["total"]["GB"] > 0
    assert c["card_minutes"]["512"]
