"""Power saver: simulated battery states (percentage, AC, charging, Low Power Mode, unplugged for 10 minutes), the floor, the light-work floor, the API shape, pmset parsing."""
import json, time
import pytest
from helpers_lite import lite
from dit import db, power


@pytest.fixture
def pw(lite, monkeypatch):
    def set_(**kw):
        monkeypatch.setattr(power, "FAKE", {"has_battery": True, "ac": False, "charging": False, "low_power_mode": False, "minutes_remaining": 120, **kw})
        power._cache["v"] = None
    power._state["unplugged_at"] = None
    return set_


def test_defaults_and_manual_switch(pw):
    pw(pct=50)
    s = power.status()
    assert s["power_saver"] == {"on": False, "auto": True, "floor_pct": 30} and s["power_saver_active"] is False and s["heavy_work_allowed"] is True
    power.set_settings(on=True)
    pw(pct=28)
    s = power.status()
    assert s["power_saver_active"] and s["active_because"] == "switched on" and s["heavy_work_allowed"] is False and s["wait_reason"] == "Waiting: battery 28%, floor 30%"
    assert power.gate(light=True) == (True, None)                                       # light work: floor 15
    pw(pct=29)
    assert power.gate()[0] is False
    pw(pct=30)
    assert power.gate() == (True, None)
    pw(pct=10, ac=True)                                                                 # AC lifts the floor
    assert power.gate() == (True, None)
    pw(pct=10, charging=True)
    assert power.gate() == (True, None)
    power.set_settings(floor_pct=50)
    pw(pct=45)
    assert power.gate() == (False, "Waiting: battery 45%, floor 50%") and power.gate(override=True) == (True, None)
    with pytest.raises(ValueError):
        power.set_settings(floor_pct=2)
    with pytest.raises(ValueError):
        power.set_settings(floor_pct=True)


def test_auto_turns_on_by_low_power_mode_and_after_ten_minutes_unplugged(pw):
    pw(pct=20, low_power_mode=True)
    assert power.effective()[0] and power.effective()[1] == "macOS Low Power Mode" and power.gate()[0] is False
    power.set_settings(auto=False)                                                      # the person can still override: auto off, switch off
    assert power.effective()[0] is False and power.gate() == (True, None)
    power.set_settings(auto=True)
    pw(pct=20)
    power._state["unplugged_at"] = time.time() - 300
    power._cache["v"] = None
    assert power.effective()[0] is False                                                # 5 minutes unplugged: not yet
    power._state["unplugged_at"] = time.time() - 700
    power._cache["v"] = None
    on, why = power.effective()
    assert on and why.startswith("unplugged for 11 min") and power.gate()[0] is False
    pw(pct=20, ac=True)                                                                 # plugging in resets the clock and lifts everything
    power.read()
    assert power._state["unplugged_at"] is None and power.effective()[0] is False


def test_desktop_without_a_battery_is_never_held(pw):
    pw(pct=None, has_battery=False, ac=True)
    power.set_settings(on=True)
    assert power.gate() == (True, None)


def test_pmset_output_is_parsed(monkeypatch):
    out = {"/usr/bin/pmset -g batt": "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t57%; discharging; 3:41 remaining present: true\n",
           "/usr/bin/pmset -g": " lowpowermode         1\n"}
    monkeypatch.setattr(power, "FAKE", None)
    monkeypatch.setattr(power, "_run", lambda argv, timeout=8: out.get(" ".join(argv), ""))
    monkeypatch.setattr(power, "_capacity_wh", lambda: 70.0)
    v = power.read(force=True)
    assert (v["pct"], v["ac"], v["charging"], v["minutes_remaining"], v["low_power_mode"], v["has_battery"]) == (57, False, False, 221, True, True)
    out["/usr/bin/pmset -g batt"] = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t80%; charging; 0:45 remaining present: true\n"
    v = power.read(force=True)
    assert (v["pct"], v["ac"], v["charging"]) == (80, True, True)
    out["/usr/bin/pmset -g batt"] = "Now drawing from 'AC Power'\n"
    v = power.read(force=True)
    assert v["has_battery"] is False and v["ac"] is True
    power._cache["v"] = None


def test_energy_estimate_is_a_percentage_of_the_battery(monkeypatch):
    monkeypatch.setattr(power, "_capacity_wh", lambda: 70.0)
    j = power.joules(cpu_s=100, wall_s=60, hw=False)
    assert power.battery_pct_for(j) == round(100 * (j / 3600.0) / 70.0, 1) and power.joules(10, 60, True) < power.joules(100, 60, False)
