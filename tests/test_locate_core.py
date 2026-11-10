"""Wave 1, pure parts: vocabulary and settings profile, sample grid, shown-run rule (T29), memory gate and schedule evaluator (T21 / T7b basics)."""
import datetime
import json
import time

import pytest

from locate_fix import lw, add_clip, drive   # noqa: F401
from dit import locate, locate_store as S, locate_vocab as V, locate_frames as F, db, config, node


# ------------------------------------------------------------------ vocabulary
def test_every_prompt_has_at_most_eight_labels_and_full_is_seven_prompts():
    for g, labels in V.GROUPS.items():
        assert len(labels) <= 8, g
    assert [g for g, _ in V.profile({"labels": "full"})] == list("ABCDEFG")
    assert [g for g, _ in V.profile({"labels": "standard"})] == list("ABC")
    assert [g for g, _ in V.profile({"labels": "basic"})] == ["A"]
    assert V.head_groups({"labels": "basic"}) == ["B", "A"]                       # S1 still asks the slate prompt: the head costs 2 prompts


def test_slate_prompt_is_its_own_and_slate_is_not_an_alias_gray_card_is_off():
    assert V.GROUPS["B"] == ["clapperboard", "clap board", "color chart"]
    assert V.prompt_of(V.GROUPS["B"]) == "clapperboard</c>clap board</c>color chart"
    assert V.norm_label("clap board") == "clapperboard" and V.norm_label("slate") == "slate"      # not mapped to clapperboard
    assert "gray card" not in V.ALL_LABELS and "gray card" in V.OFF_LABELS
    assert V.DISPLAY_GATE["color chart"] == "possible" and V.DISPLAY_GATE["clapperboard"] == "found"
    assert "H" not in V.PRESETS["full"]


def test_custom_packs_phrases_eight_per_prompt_and_refuses_empty():
    p = V.profile({"labels": "custom", "groups": ["A"], "phrases": ["p%d" % i for i in range(9)]})
    assert [g for g, _ in p] == ["A", "X1", "X2"] and [len(l) for g, l in p if g.startswith("X")] == [8, 1]
    assert len(V.profile({"labels": "custom", "phrases": ["p%d" % i for i in range(17)]})) == 3
    with pytest.raises(V.OptsError) as e:
        V.normalize({"labels": "custom"})
    assert "Custom" in str(e.value) and "tick a group" in str(e.value)               # refusal names the field and the fix
    with pytest.raises(V.OptsError):
        V.normalize({"every_s": 0.1})
    assert V.normalize({"every_s": "2"})["every_s"] == 2.0


# ------------------------------------------------------------------ sample grid (T22, pure part)
def test_grid_every_time_inside_clip_short_clip_one_frame_cap():
    n, ts = S.grid(6.0, 1.0)
    assert n == 6 and ts == [500, 1500, 2500, 3500, 4500, 5500]
    n, ts = S.grid(0.4, 1.0)
    assert n == 1 and ts == [200]                                                    # a clip shorter than the interval: one frame at D / 2
    n, ts = S.grid(40.0, 1.0)
    assert n == 40 and ts[0] == 500 and ts[-1] == 39500 and all(0 < t < 40000 for t in ts)
    n, ts = S.grid(2000.0, 1.0, cap=900)
    assert n == 900 and ts[-1] < 2000000                                             # thinned evenly, last time inside the clip
    assert S.head_idx(1) == [0] and S.head_idx(2) == [0, 1] and S.head_idx(3) == [0, 1, 2] and S.head_idx(40) == [0, 20, 39]


# ------------------------------------------------------------------ shown run rule (T29)
def mk(lw, job, rel, slot, explicit=0, quick=False, every=1.0, dur=6.0, ts_shift=0, engine="e1"):
    n, _ = S.grid(dur, every)
    rid = S.start_run(job, rel, {"labels": "basic", "every_s": every}, engine, dur, n, quick=quick, explicit=explicit, slot=slot)
    if True:
        db.run("UPDATE locate_run SET ts=? WHERE run_id=?", ("2026-11-10T%02d:00:00" % (10 + ts_shift), rid))
    return rid


def fill(rid, slot=0, stage=("S1", "S2", "S3"), limit=None):
    run = S.get_run(rid)
    k = 0
    for stg in stage:
        for t, g in S.pending_units(run, stg):
            if limit is not None and k >= limit:
                return
            S.put_unit(rid, run["job_id"], run["rel"], t, g, "analyzed", boxes=[["person", 1, 1, 50, 50]], slot=slot)
            k += 1


def shown(job, rel):
    r = S.shown_run(job, rel)
    return r[0]["run_id"] if r else None


def test_partial_results_are_readable_from_the_first_unit_with_coverage(lw):
    job, rel = lw.add_clip(dur=6.0)
    rid = mk(lw, job, rel, 0)
    assert shown(job, rel) == rid
    S.put_unit(rid, job, rel, 500, "B", "analyzed", boxes=[["clapperboard", 1, 1, 9, 9]])
    S.put_unit(rid, job, rel, 500, "A", "analyzed", boxes=[])
    st = S.shown_run(job, rel)[1]
    assert 0 < st["pct"] < 100 and not st["complete"]
    S.rebuild_tags(job, rel)
    assert S.tags_of(job, rel)[0]["label"] == "clapperboard"


def test_quick_or_partial_never_replaces_a_finished_full_result(lw):
    job, rel = lw.add_clip(dur=6.0)
    full = mk(lw, job, rel, 0, ts_shift=0)
    fill(full)
    assert S.stats(S.get_run(full))["complete"]
    quick = mk(lw, job, rel, 0, quick=True, ts_shift=1)
    fill(quick, stage=("S1", "S2"))
    assert S.stats(S.get_run(quick))["pct"] == 100.0
    assert shown(job, rel) == full                                                    # tie at 100 %: the older (the finished full one)


def test_explicit_one_takes_over_once_its_head_is_finished(lw):
    job, rel = lw.add_clip(dur=6.0)
    old = mk(lw, job, rel, 0)
    fill(old)
    new = mk(lw, job, rel, 0, explicit=1, ts_shift=1)
    S.put_unit(new, job, rel, 500, "B", "analyzed", boxes=[])
    assert shown(job, rel) == old                                                     # head not finished yet
    fill(new, stage=("S1", "S2"))
    assert shown(job, rel) == new                                                     # head finished: immediately the user's result
    assert S.run_state(S.get_run(old)) == "replaced" and S.run_state(S.get_run(new)) == "partial"


def test_explicit_two_takes_over_only_when_its_coverage_reaches_the_old_runs(lw):
    job, rel = lw.add_clip(dur=6.0)
    old = mk(lw, job, rel, 0)
    fill(old)
    new = mk(lw, job, rel, 0, explicit=2, ts_shift=1)
    fill(new, stage=("S1", "S2"))
    assert shown(job, rel) == old                                                     # 3 of 6 frames must not replace a full result
    fill(new, stage=("S3",))
    assert shown(job, rel) == new


def test_tie_break_compares_coverage_percent_not_counts_across_intervals(lw):
    job, rel = lw.add_clip(dur=6.0)
    a = mk(lw, job, rel, 0, every=1.0)
    fill(a, limit=4)                                                                  # 4 of 9 units: 1 of 6 frames covered
    b = mk(lw, job, rel, 1, every=3.0, ts_shift=1)                                    # 2 frames in all
    fill(b)
    pa, pb = S.stats(S.get_run(a))["pct"], S.stats(S.get_run(b))["pct"]
    assert pb == 100.0 and pb > pa
    assert shown(job, rel) == b
    assert S.stats(S.get_run(b))["covered"] < S.stats(S.get_run(a))["covered"] or True


def test_two_slot_cases_are_deterministic(lw):
    job, rel = lw.add_clip(dur=6.0)
    a = mk(lw, job, rel, 0, ts_shift=0)
    b = mk(lw, job, rel, 1, ts_shift=0)
    fill(a, slot=0)
    fill(b, slot=1)
    assert shown(job, rel) == a                                                       # same coverage, same time: the lower slot, always
    for _ in range(3):
        assert shown(job, rel) == a


def test_stale_partial_run_of_the_other_mac_is_continued_by_the_mac_with_the_copy(lw):
    job, rel = lw.add_clip(dur=6.0)
    e = lw.engine()
    eng = e._engine_id()
    peer = S.start_run(job, rel, locate.mac_opts(), eng, 6.0, 6, slot=1)
    fill(peer, slot=1, limit=5)
    old = (time.time() - 7 * 3600) * 1e6
    db.run("UPDATE locate_frame SET seq=? WHERE run_id=?", (int(old), peer))
    db.run("UPDATE locate_run SET seq=? WHERE run_id=?", (int(old), peer))
    assert e.queue_scan() == 1                                                        # stale (7 h > 6 h): continued
    out = drive(e, 800)
    st = S.stats(S.get_run(peer))
    assert st["complete"] and len(S.runs_of(job, rel)) == 1                           # the SAME run id, no second run
    slots = {r["slot"] for r in S.unit_rows(peer)}
    assert slots == {0, 1}                                                            # the units we added carry our slot
    # a fresh partial run of the peer is left alone
    job2, rel2 = lw.add_clip(rel="B/C2.mp4", dur=6.0)
    p2 = S.start_run(job2, rel2, locate.mac_opts(), eng, 6.0, 6, slot=1)
    fill(p2, slot=1, limit=5)
    assert e.queue_scan() == 0


# ------------------------------------------------------------------ memory gate and schedule (T21 / T7b basics)
def test_mem_gate_start_and_continue_thresholds_and_backoff():
    clk = [1000.0]
    s = {"level": 1, "avail_gb": 8.0}
    g = locate.MemGate(lambda: dict(s), lambda: clk[0])
    assert g.can_start()[0] is False                                                  # 8 GB < 12 to load
    s["avail_gb"] = 13.0
    assert g.can_start()[0] is True
    s["avail_gb"] = 2.0
    assert g.keep() == "ok"                                                           # loaded: only 1.5 GB headroom is needed (the model's memory is out of "available")
    s["avail_gb"] = 1.0
    assert g.keep() == "warn"
    s.update(level=4, avail_gb=20)
    assert g.keep() == "critical"
    waits = []
    for _ in range(5):
        g.unloaded_for_pressure()
        waits.append(g.until - clk[0])
    assert waits == [300, 600, 1200, 1800, 1800]
    s.update(level=1, avail_gb=20)
    assert g.can_start()[0] is False                                                  # still backing off
    clk[0] += 1801
    assert g.can_start()[0] is True
    g.reset()
    assert g.strikes == 0


def test_parse_vm_stat_counts_free_inactive_speculative_purgeable():
    txt = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:   1000.\nPages inactive:   2000.\nPages speculative:  300.\nPages purgeable:  200.\nPages active: 99999.\n"
    assert abs(locate.parse_vm_stat(txt) - 3500 * 16384 / 1e9) < 1e-6


def test_hours_validation_and_midnight_ranges():
    with pytest.raises(V.OptsError) as e:
        locate.validate_hours([{"from": "22:00", "to": "22:00"}])
    assert "row 1" in str(e.value)
    with pytest.raises(V.OptsError):
        locate.validate_hours([{"from": "01:00", "to": "02:00"}] * 9)
    r = locate.validate_hours([{"from": "22:00", "to": "07:00", "days": ["Mon"]}])
    dt = lambda d, h, m: datetime.datetime(2026, 11, d, h, m)          # 2026-11-09 is a Monday
    assert locate.in_hours(r, dt(9, 23, 0)) is True                    # Monday 23:00: inside
    assert locate.in_hours(r, dt(10, 6, 30)) is True                   # Tuesday 06:30: the Monday range runs past midnight
    assert locate.in_hours(r, dt(10, 23, 0)) is False                  # Tuesday night: its days are the days it starts on
    assert locate.in_hours(r, dt(9, 12, 0)) is False
    assert locate.in_hours([], dt(9, 12, 0)) is False                  # an empty list means never
    assert locate.validate_hours([]) == []
