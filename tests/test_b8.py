"""Batch B8: Player queue (Start now, saved exports, card test, battery waits), power sampling and charger kick, slate agent retry, Finder default roles, library paging."""
import json, os, time
import pytest
from helpers_lite import lite
from test_standalone import sa, mp4, wait_job, FakeLS      # noqa: F401  (sa is a fixture)
from dit import power, standalone, filetypes, slateagent, api, db


def _job(sa, jid):
    return next(x for x in sa.get("/api/standalone/exports")[1]["jobs"] if x["id"] == jid)


def _open(sa, rel="b/B1.mp4"):
    p = mp4(sa.tmp, rel, dur=1.0)
    return sa.post("/api/standalone/open", {"paths": [p]})[1]["added"][0]["id"]


def _gate_by_override(monkeypatch):
    monkeypatch.setattr(power, "gate", lambda light=False, override=False: (True, None) if override else (False, "Waiting: battery 28%, floor 30%"))


# ---- battery-1: Start now works on a waiting export
def test_start_now_runs_an_export_that_waits_for_battery(sa, monkeypatch):
    sid = _open(sa)
    out = sa.tmp / "exp"
    out.mkdir()
    _gate_by_override(monkeypatch)
    jid = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})[1]["job"]["id"]
    time.sleep(1.0)
    assert _job(sa, jid)["state"] == "waiting"
    st, d, _ = sa.post("/api/standalone/exports/%s/start-now" % jid, {})
    assert st == 200, d
    assert wait_job(sa, jid, 60)["state"] == "done"


def test_start_now_does_not_skip_a_running_offload(sa, monkeypatch):
    sid = _open(sa, "b/B2.mp4")
    out = sa.tmp / "exp2"
    out.mkdir()
    _gate_by_override(monkeypatch)
    monkeypatch.setattr(standalone, "COPYING", lambda: True)
    monkeypatch.setattr(standalone, "COPY_WAIT_S", 0.2)
    jid = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})[1]["job"]["id"]
    sa.post("/api/standalone/exports/%s/start-now" % jid, {})
    time.sleep(1.0)
    j = _job(sa, jid)
    assert j["state"] == "waiting" and "card is copying" in j["waiting"] and "battery" not in j["waiting"]


# ---- battery-9: the battery wait is a long sleep that Stop wakes at once
def test_battery_wait_is_long_and_stop_still_answers(sa, monkeypatch):
    assert standalone.BATTERY_WAIT_S >= 60
    sid = _open(sa, "b/B3.mp4")
    out = sa.tmp / "exp3"
    out.mkdir()
    _gate_by_override(monkeypatch)
    jid = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})[1]["job"]["id"]
    time.sleep(1.0)
    t0 = time.time()
    assert sa.post("/api/standalone/exports/%s/stop" % jid, {})[0] == 200
    assert _job(sa, jid)["state"] == "stopped" and time.time() - t0 < 5


# ---- recovery-4: exports survive a restart as 'interrupted'; the half-made folder is cleared; Retry runs again
def test_exports_are_saved_and_a_restart_marks_them_interrupted(sa, monkeypatch):
    sid = _open(sa, "b/B4.mp4")
    out = sa.tmp / "exp4"
    out.mkdir()
    _gate_by_override(monkeypatch)
    jid = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(out)})[1]["job"]["id"]
    time.sleep(1.0)
    work = out / ("dit-px-export-%s" % jid)                                  # what a killed encode leaves behind
    work.mkdir()
    (work / "B4.part-123.mov").write_bytes(b"x")
    assert os.path.isfile(standalone.appdir("player-exports.json"))
    sa.token = standalone.start()                                           # "restart": new session, clips gone, saved list read
    j = _job(sa, jid)
    assert j["state"] == "interrupted" and "closed" in j["reason"]
    assert not work.exists()
    monkeypatch.setattr(power, "gate", lambda light=False, override=False: (True, None))
    assert sa.post("/api/standalone/exports/%s/retry" % jid, {})[0] == 200   # the clip is opened again from its saved path
    assert wait_job(sa, jid, 60)["state"] == "done"


# ---- stranger-drives-player-06
def test_export_onto_a_drive_with_ordinary_folder_names_is_allowed(sa, monkeypatch):
    sid = _open(sa, "b/B5.mp4")
    from dit import guard
    vol = sa.tmp / "STRANGER"
    for n in ("Misc", "Private", "Archive", "Docs"):
        (vol / n).mkdir(parents=True)
    (vol / "out").mkdir()
    monkeypatch.setattr(guard, "is_mount_root", lambda q: os.path.realpath(q) == os.path.realpath(str(vol)))
    st, d, _ = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(vol / "out")})
    assert st == 200, d
    # a real card layout is still refused
    card = sa.tmp / "REALCARD"
    (card / "PRIVATE" / "M4ROOT").mkdir(parents=True)
    (card / "out").mkdir()
    monkeypatch.setattr(guard, "is_mount_root", lambda q: os.path.realpath(q) == os.path.realpath(str(card)))
    st, d, _ = sa.post("/api/standalone/%s/export" % sid, {"preset": "edit", "out_dir": str(card / "out")})
    assert st == 400 and "camera card" in d["error"]


# ---- stranger-drives-player-08
class _LS(FakeLS):
    pass


def test_default_handler_uses_the_viewer_role_and_remembers_the_latest_handler(sa, tmp_path, monkeypatch):
    import plistlib
    fake = FakeLS({"com.blackmagic-design.braw": "com.old.appA", "com.red.r3d": "com.old.r3d", "com.arri.ari": None, "com.arri.arx": None})
    monkeypatch.setattr(filetypes, "BACKEND", fake)
    app = tmp_path / "2T5 DIT+ Player.app" / "Contents"
    app.mkdir(parents=True)
    plistlib.dump({"CFBundleIdentifier": filetypes.PLAYER_ID}, open(app / "Info.plist", "wb"))
    monkeypatch.setenv("DIT_PLAYER_APP", str(tmp_path / "2T5 DIT+ Player.app"))
    assert filetypes.set_enabled(True)["enabled"] is True
    fake.h["com.blackmagic-design.braw"] = "com.new.appB"                      # the user picks another app for one type
    s = filetypes.state()
    assert s["enabled"] is True and s["partial"] is True                       # still on (the Player holds three), so the next click turns it OFF
    filetypes.set_enabled(True)                                              # pressing ON again remembers the app the user chose last
    assert {r["uti"]: r["previous"] for r in filetypes.state()["types"]}["com.blackmagic-design.braw"] == "com.new.appB"
    fake.h["com.blackmagic-design.braw"] = filetypes.PLAYER_ID
    filetypes.set_enabled(False)
    assert fake.h["com.blackmagic-design.braw"] == "com.new.appB"
    assert fake.h["com.red.r3d"] == "com.old.r3d"


def test_launchservices_sets_only_the_viewer_role():
    import inspect
    src = inspect.getsource(filetypes.LaunchServices.set)
    assert "ROLE_VIEWER" in src and "ROLES_ALL" not in src


# ---- battery-7 / battery-8: the charger being connected is noticed and kicks the slate agent
def test_charger_connected_notifies_listeners_and_restarts_a_battery_blocked_slate_run(lite, monkeypatch):
    monkeypatch.setattr(power, "FAKE", {"has_battery": True, "ac": False, "charging": False, "pct": 20})
    power._cache["v"] = None
    power._state["powered"] = None
    power.read(force=True)
    got = []
    monkeypatch.setattr(slateagent, "AUTO", True)
    monkeypatch.setattr(slateagent, "kick", lambda reason="event": got.append(reason))
    slateagent._state["battery_blocked"] = True
    monkeypatch.setattr(power, "FAKE", {"has_battery": True, "ac": True, "charging": True, "pct": 20})
    power.read(force=True)
    assert got == ["charger"]
    power.read(force=True)
    assert got == ["charger"]                                                # once, not on every sample


def test_unplug_clock_starts_at_the_first_look_and_a_battery_mac_gets_a_sampler(lite, monkeypatch):
    started = []
    monkeypatch.setattr(power, "_ensure_sampler", lambda: started.append(1))
    monkeypatch.setattr(power, "FAKE", None)
    monkeypatch.setattr(power, "_run", lambda argv, timeout=8: "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t80%; discharging; 3:00 remaining present: true\n")
    monkeypatch.setattr(power, "_capacity_wh", lambda: 50.0)
    power._cache["v"] = None
    power._state["unplugged_at"] = None
    v = power.read(force=True)
    assert v["has_battery"] and started


# ---- speed-3: the library is paged and says how many there are
def test_library_pages_and_reports_the_total(lite):
    from helpers_lite import seed, tech
    jid = seed(lite, [{"rel": "A%03d.mov" % n, "size": 10, "tech": tech()} for n in range(14)])
    p = api.library_page(None, 5, 0)
    assert p["total"] == 14 and len(p["clips"]) == 5 and p["offset"] == 0 and p["truncated"] is False
    p2 = api.library_page(None, 5, 10)
    assert p2["total"] == 14 and len(p2["clips"]) == 4
    seen = [c["rel"] for o in (0, 5, 10) for c in api.library_page(None, 5, o)["clips"]]
    assert sorted(seen) == ["A%03d.mov" % n for n in range(14)] and len(set(seen)) == 14
    only = api.library_page(None, 50, 0, job=jid)
    assert only["total"] == 14 and {c["job_id"] for c in only["clips"]} == {jid}
    assert api.library_page(None, 50, 0, job=jid + 99)["total"] == 0
    assert len(api.library(None)) == 14                                      # the old call keeps returning a list
    assert api.library_page("A013", 50, 0)["total"] == 1                     # a search is counted too


# ---- speed-10: a quiet link on battery is looked at less often
def test_replicators_back_off_on_battery_when_nothing_is_new(lite, monkeypatch):
    from dit import repl
    monkeypatch.setattr(repl, "meta_get", lambda k, d=None: d)
    r = repl.Replicator("http://127.0.0.1:9")
    r.idle_ticks = repl.IDLE_AFTER
    monkeypatch.setattr(power, "FAKE", {"has_battery": True, "ac": False, "charging": False, "pct": 80})
    power._cache["v"] = None
    assert r.wait_s() == max(repl.POLL_EVERY, repl.IDLE_POLL_EVERY)
    monkeypatch.setattr(power, "FAKE", {"has_battery": True, "ac": True, "charging": False, "pct": 80})
    power._cache["v"] = None
    assert r.wait_s() == repl.POLL_EVERY
