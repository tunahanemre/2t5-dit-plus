"""Power saver mode (2026-11-08): the laptop may run a whole shoot day on battery, so optional heavy work is battery-aware. The state is read
on demand (a queue wake-up, an API call), cached for 30 s; a Mac WITH a battery also looks once every 5 minutes so the unplug time and a connected charger are noticed.

ALWAYS at full priority, never deferred: offload, copy, verify.
OPTIONAL heavy work (proxies / dailies, RAW frame decode): always runs at macOS background QoS (taskpolicy -b); with Power saver on and the Mac on battery it also waits below the
battery FLOOR (default 30 %): "Waiting: battery 28%, floor 30%". Light work (sound sync, slate OCR) keeps going down to 15 %. Charging or AC lifts the floor. "Start now" on a job
overrides the floor for that job.
Power saver = setting `power_saver: {on, auto, floor_pct}`. `on` is the manual switch. With `auto` it also turns itself on when macOS is in Low Power Mode or the Mac has been
unplugged for more than 10 minutes; a person can still switch it off (on false, auto false)."""
from __future__ import annotations
import os, re, subprocess, threading, time
from . import db

TTL = 30.0
UNPLUGGED_AFTER_S = 600
LIGHT_FLOOR = 15
DEFAULT = {"on": False, "auto": True, "floor_pct": 30}
FAKE = None                                  # tests: a dict like read() returns (pct, ac, charging, low_power_mode, minutes_remaining, has_battery) replaces the real readings
_cache = {"t": 0.0, "v": None}
_state = {"unplugged_at": None, "cap": None, "powered": None, "sampler": None}
SAMPLE_EVERY_S = 300
SAMPLE_STOP = threading.Event()
LISTENERS = []                               # callables fn(why): told when the charger is connected


def _run(argv, timeout=8):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _capacity_wh():
    """Battery capacity in Wh from ioreg (no sudo): AppleRawMaxCapacity (mAh) x Voltage (mV). None on a desktop."""
    if _state["cap"] is None:
        out = _run(["/usr/sbin/ioreg", "-rn", "AppleSmartBattery"])
        mah = re.search(r'"AppleRawMaxCapacity"\s*=\s*(\d+)', out) or re.search(r'"MaxCapacity"\s*=\s*(\d+)', out)
        mv = re.search(r'"Voltage"\s*=\s*(\d+)', out)
        _state["cap"] = (int(mah.group(1)) * int(mv.group(1)) / 1e6) if mah and mv and int(mah.group(1)) > 100 else 0.0
    return _state["cap"] or None


def read(force=False):
    """{has_battery, pct, ac, charging, minutes_remaining, low_power_mode, unplugged_s, capacity_wh}."""
    now = time.time()
    if not force and _cache["v"] is not None and now - _cache["t"] < TTL and FAKE is None:
        return _cache["v"]
    if FAKE is not None:
        v = {"has_battery": True, "pct": 100, "ac": True, "charging": False, "minutes_remaining": None, "low_power_mode": False, **FAKE}
    else:
        b = _run(["/usr/bin/pmset", "-g", "batt"])
        has = "InternalBattery" in b
        m = re.search(r"(\d+)%;\s*([^;]+);\s*(?:(\d+):(\d+) remaining|\(no estimate\)|[^;\n]*)", b)
        ac = "AC Power" in b
        state = (m.group(2).strip().lower() if m else "")
        rem = int(m.group(3)) * 60 + int(m.group(4)) if m and m.group(3) else None
        lp = re.search(r"lowpowermode\s+(\d)", _run(["/usr/bin/pmset", "-g"]))
        v = {"has_battery": has, "pct": int(m.group(1)) if m else None, "ac": ac or not has, "charging": state.startswith("charging") or state.startswith("finishing"), "minutes_remaining": rem,
             "low_power_mode": bool(lp and lp.group(1) == "1")}
    powered = bool(v["ac"] or v["charging"])
    if powered:
        _state["unplugged_at"] = None
    elif _state["unplugged_at"] is None:
        _state["unplugged_at"] = now
    v["unplugged_s"] = round(now - _state["unplugged_at"]) if _state["unplugged_at"] else 0
    v["capacity_wh"] = None if FAKE is not None else _capacity_wh()
    _cache["v"], _cache["t"] = v, now
    was = _state["powered"]
    _state["powered"] = powered
    if was is False and powered:                              # the charger was just connected: work that waited for the battery may go now
        _notify("charger")
    if v["has_battery"] and FAKE is None:
        _ensure_sampler()
    return v


def _notify(why):
    for fn in list(LISTENERS):
        try:
            fn(why)
        except Exception:
            pass


def _sample_loop():
    while True:
        SAMPLE_STOP.wait(SAMPLE_EVERY_S)
        if SAMPLE_STOP.is_set():
            return
        try:
            read(force=True)
        except Exception:
            pass


def _ensure_sampler():
    """A Mac with a battery looks at its power source every SAMPLE_EVERY_S, so the 'unplugged for 10 minutes' clock starts within minutes of the unplug (not when a job first
    happens to ask) and a connected charger is noticed. Two tiny pmset calls per sample; no sampling at all on a desktop."""
    if _state["sampler"] is None or not _state["sampler"].is_alive():
        t = threading.Thread(target=_sample_loop, daemon=True, name="power-sampler")
        _state["sampler"] = t
        t.start()


def settings():
    s = db.get_setting("power_saver", None)
    return {**DEFAULT, **(s if isinstance(s, dict) else {})}


def set_settings(on=None, auto=None, floor_pct=None):
    s = settings()
    if on is not None:
        s["on"] = bool(on)
    if auto is not None:
        s["auto"] = bool(auto)
    if floor_pct is not None:
        if isinstance(floor_pct, bool) or not isinstance(floor_pct, (int, float)) or not 5 <= floor_pct <= 90:
            raise ValueError("floor_pct is a battery percentage, 5 to 90")
        s["floor_pct"] = int(floor_pct)
    db.set_setting("power_saver", s)
    return status()


def effective(r=None):
    """(is power saver on right now, why)."""
    r = r or read()
    s = settings()
    if s["on"]:
        return True, "switched on"
    if s["auto"] and r["low_power_mode"]:
        return True, "macOS Low Power Mode"
    if s["auto"] and r["has_battery"] and not r["ac"] and not r["charging"] and r["unplugged_s"] >= UNPLUGGED_AFTER_S:
        return True, "unplugged for %d min" % (r["unplugged_s"] // 60)
    return False, None


def gate(light=False, override=False):
    """May optional work start now? -> (ok, reason). Offload / copy / verify never call this."""
    r = read()
    on, _why = effective(r)
    if not on or not r["has_battery"] or r["ac"] or r["charging"] or r["pct"] is None:
        return True, None
    floor = min(LIGHT_FLOOR, settings()["floor_pct"]) if light else settings()["floor_pct"]
    if r["pct"] >= floor or override:
        return True, None
    return False, "Waiting: battery %d%%, floor %d%%" % (r["pct"], floor)


def locate_gate():
    """May the object finder run now?  Mains only (spec 4.1.5): on battery, and in Low Power Mode, it waits.  A desktop Mac (no battery) is always on mains. -> (ok, reason).
    Read through the 30 s cache, so an unplug is noticed within about 30 s plus the prompt in flight."""
    r = read()
    if r["low_power_mode"]:
        return False, "Waiting: macOS Low Power Mode, runs when it is off"
    if not r["has_battery"] or r["ac"] or r["charging"]:
        return True, None
    return False, "Waiting: on battery, runs when plugged in"


TASKPOLICY = "/usr/sbin/taskpolicy"


def bg(argv):
    """argv started at macOS background QoS (taskpolicy -b): the child yields to everything else and runs on the efficiency cores. For optional work only (never offload / copy / verify)."""
    return ([TASKPOLICY, "-b"] if os.access(TASKPOLICY, os.X_OK) else []) + list(argv)


def wait_light(stop_ev=None, poll=15.0):
    """Block while light optional work (sound sync, slate reading) must wait for the battery floor. Returns True when it may go, False when `stop_ev` was set first."""
    while True:
        ok, _why = gate(light=True)
        if ok:
            return True
        if stop_ev is not None:
            if stop_ev.wait(poll):
                return False
        else:
            time.sleep(poll)


def status():
    r = read()
    on, why = effective(r)
    ok, reason = gate()
    s = settings()
    return {"battery": {k: r[k] for k in ("has_battery", "pct", "ac", "charging", "minutes_remaining", "unplugged_s", "capacity_wh")}, "low_power_mode": r["low_power_mode"],
            "power_saver": {"on": s["on"], "auto": s["auto"], "floor_pct": s["floor_pct"]}, "power_saver_active": on, "active_because": why, "heavy_work_allowed": ok, "wait_reason": reason,
            "light_floor_pct": min(LIGHT_FLOOR, s["floor_pct"])}


# ---------------------------------------------------------------------------------------------------------------- energy estimate
# Model, not a power meter (powermetrics needs root): average package power while an encode runs, derived from MEASURED cpu-seconds per frame (see the report) x a fixed
# per-core cost, plus the media engine. Hardware (VideoToolbox) encodes use the media engine and a fraction of a core.
W_PER_CPU_CORE = 2.6
W_MEDIA_ENGINE = 1.2
BASE_W = 1.0


def joules(cpu_s, wall_s, hw):
    return cpu_s * W_PER_CPU_CORE + (W_MEDIA_ENGINE * wall_s if hw else 0.0) + BASE_W * wall_s


def battery_pct_for(j):
    cap = _capacity_wh()
    return round(100.0 * (j / 3600.0) / cap, 1) if cap else None
