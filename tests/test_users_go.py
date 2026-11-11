"""fix/users-go-tiles-speed (2026-11-11), the maintainer's first real offload test.

1. The copy starts only on the person's Start press.
   Seeding always writes 'ask'; 'auto' is an explicit opt-in (Settings, or the agent door verb setting.set), and the opt-in still works.
2. "3641 MB/s on a USB hard drive": a write rate is bytes that reached the disk (fsync), never the time spent inside write() (page cache).
   Peak is never below the average or the value shown, no rate beats the physical limit of the run, the bottleneck line uses the same numbers as the panels."""
import pytest
from dit import audit, choice, db, door, live, config


def _history(name="BACKUP-X"):
    db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,sentinel_id,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)", (name, None, "UUID-" + name, 10**12, "SENT-" + name, db.now(), db.now()))


def _reseed():
    for k in ("drive_choice_seeded", "card_start"):
        db.run("DELETE FROM setting WHERE key=?", (k,))
    choice.seed_once()


def test_seeding_writes_ask_on_a_mac_with_history_and_on_a_fresh_one(w):
    _history()
    _reseed()
    assert db.get_setting("card_start") == "ask", "history used to seed 'auto' (the mini, 2026-11-08): the copy started by itself"
    for t in ("drive_choice", "drive"):
        db.run("DELETE FROM %s" % t)
    _reseed()
    assert db.get_setting("card_start") == "ask"
    assert config.DEFAULTS["card_start"] == "ask"


def test_an_explicit_choice_survives_a_restart_seeding_runs_once(w):
    db.set_setting("card_start", "auto")
    db.run("DELETE FROM setting WHERE key='drive_choice_seeded'")
    choice.seed_once()
    assert db.get_setting("card_start") == "auto", "seeding never overrides a value that exists"


def test_door_setting_set_is_dit_only_audited_and_limited_to_card_start(w):
    db.set_setting("card_start", "auto")
    r = door.act(w.hub, "dit", "full", "setting.set", {"key": "card_start", "value": "ask"})
    assert r["ok"] and r["old"] == "auto" and r["new"] == "ask" and db.get_setting("card_start") == "ask"
    r = door.act(w.hub, "dit", "full", "setting.set", {"key": "card_start", "value": "auto"})          # the opt-in still works
    assert db.get_setting("card_start") == "auto"
    for bad in ({"key": "card_start", "value": "yes"}, {"key": "write_limits", "value": {}}, {"key": "make_proxies", "value": True}, {}):
        with pytest.raises(ValueError):
            door.act(w.hub, "dit", "full", "setting.set", bad)
    with pytest.raises(door.Denied):
        door.act(w.hub, "post-agent", "read", "setting.set", {"key": "card_start", "value": "ask"})
    with pytest.raises(door.Denied):
        door.act(w.hub, None, None, "setting.set", {"key": "card_start", "value": "ask"})
    assert db.get_setting("card_start") == "auto"
    assert "setting_set_by_agent" in str(audit.tail(30)), "audit-logged"


# ---- the write meter ---------------------------------------------------------------------------------------------------------------------
def test_a_cache_burst_is_not_a_disk_rate():
    m = live.Meter(durable=True)
    t = 5000.0
    m.add(2_000_000_000, 0.4, now=t + 0.5)                      # 2 GB handed to the page cache in 0.4 s of write() time: the old meter said 5000 MB/s
    assert m.total == 2_000_000_000
    assert m.now_mbs(now=t + 1.5) == 0 and m.dev_mbs(now=t + 1.5) == 0 and m.avg_mbs() == 0, "nothing reached the disk yet"
    m.add_span(2_000_000_000, t, t + 20.0)                     # fsync returned after 20 s: that is 100 MB/s
    assert round(m.avg_mbs()) == 100
    assert max(m.series(now=t + 20.5)) < 105
    assert 90 <= m.dev_mbs(now=t + 20.5) <= 105
    assert m.peak_mbs() >= m.avg_mbs()


def test_peak_is_never_below_average_or_the_value_shown():
    m = live.Meter(durable=True)
    t = 9000.0
    for i, (n, secs) in enumerate([(300_000_000, 6.0), (100_000_000, 4.0), (600_000_000, 5.0), (50_000_000, 5.0)]):
        m.add_span(n, t, t + secs); t += secs
    avg, now = m.avg_mbs(), m.now_mbs(now=t)
    assert m.peak_mbs() >= avg - 0.05 and m.peak_mbs() >= now - 0.05
    r = Meter_snapshot_peak(m, now)
    assert r >= avg and r >= now


def Meter_snapshot_peak(m, now):
    """What Telemetry.snapshot reports: max of the meter's peak, the shown value and the average."""
    return round(max(m.peak_mbs(), m.now_mbs(now), m.avg_mbs()), 1)


def test_the_running_peak_survives_the_sixty_second_window():
    m = live.Meter()
    t = 100.0
    m.add(100_000_000, 0.5, now=t + 0.2)                        # a 200 MB/s second
    for i in range(1, 90):
        m.add(10_000_000, 0.5, now=t + i + 0.2)                 # then 20 MB/s for 89 s: the 200 MB/s second falls out of the 60 s buckets
    assert m.peak_mbs() >= 199


def test_no_rate_above_the_physical_limit_of_a_throttled_run():
    """A 20 MB/s destination: 640 MB in 32 s however fast write() returned. Every figure of the meter stays at the limit."""
    m = live.Meter(durable=True)
    t = 2000.0
    for i in range(8):                                          # eight files of 80 MB, each durable 4 s after the previous
        m.add(80_000_000, 0.05, now=t + i * 4 + 0.05)           # write() into the cache: instant
        m.add_span(80_000_000, t + i * 4, t + (i + 1) * 4)
    for probe in (t + 10.5, t + 20.5, t + 32.5):
        assert m.now_mbs(now=probe) <= 21 and m.dev_mbs(now=probe) <= 21
    assert m.avg_mbs() <= 20.5 and m.peak_mbs() <= 21 and max(m.series(now=t + 32.5)) <= 21
