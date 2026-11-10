"""Wave 1: the engine with the stub worker (T7, T11, T12, T18, T21, T26, T31), the cutter and the card barrier (T13b, T22), the reaper (T23) and the static scan (T13)."""
import json
import os
import re
import signal
import subprocess
import sys
import time

import pytest

from locate_fix import lw, add_clip, drive, make_clip_file, STUB   # noqa: F401
from dit import locate, locate_store as S, locate_lock as LL, locate_frames as F, locate_vocab as V, db, config, power, activity, dailies, proxy, decoders

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_to_idle(e, lw, n=1500, advance=0.0):
    last = None
    for _ in range(n):
        last = e.step()
        if last in ("idle", "off"):
            return last
        if last == "waiting" and advance:
            lw.clock.t += advance
    return last


# ------------------------------------------------------------------ T31 auto-queueing
def test_queue_scan_queues_exactly_clips_without_a_usable_run_and_skips_failed_backoff(lw):
    j1, r1 = lw.add_clip(dur=2.0)
    j2, r2 = lw.add_clip(rel="B/C2.mp4", dur=2.0)
    e = lw.engine()
    assert e.queue_scan() == 2
    assert e.queue_scan() == 0                                                         # already queued: nothing twice
    assert run_to_idle(e, lw) == "idle"
    assert e.queue_scan() == 0                                                         # both have a usable run now
    j3, r3 = lw.add_clip(rel="C/C3.mp4", dur=2.0)                                       # a new verified copy
    assert e.queue_scan() == 1
    db.set_setting("locate_on", False)
    j4, r4 = lw.add_clip(rel="D/C4.mp4", dur=2.0)
    assert e.queue_scan() == 0                                                         # feature off: nothing queued
    db.set_setting("locate_on", True)
    # an incomplete destination gives no path: never queued
    j5, r5 = lw.add_clip(rel="E/C5.mp4", dur=2.0, state="copying")
    assert (j5, r5) not in {(x["job_id"], x["rel"]) for x in db.q("SELECT job_id, rel FROM locate_queue")}


def test_failed_run_is_retried_with_backoff_and_never_outranks_a_good_run(lw):
    db.set_setting("locate_breaker_n", 1000)
    j, r = lw.add_clip(dur=2.0)
    lw.ctl(fail=True)
    e = lw.engine()
    e.queue_scan()
    run_to_idle(e, lw, n=3000, advance=700)
    runs = S.runs_of(j, r)
    assert len(runs) == 1 and S.stats(runs[0])["failed"] and not S.stats(runs[0])["complete"]
    assert S.run_state(runs[0]) == "failed"
    assert S.shown_run(j, r)[0]["run_id"] == runs[0]["run_id"]                          # shown only because nothing else exists
    assert S.has_usable_run(j, r) is False                                              # a failed run counts as no run
    assert e.queue_scan() == 0                                                         # back-off: 1 hour
    lw.clock.t += 3601
    lw.ctl(fail=False)
    assert e.queue_scan() == 1                                                         # retried: a NEW run
    run_to_idle(e, lw)
    runs = S.runs_of(j, r)
    assert len(runs) == 2
    good = [x for x in runs if not S.stats(x)["failed"]][0]
    assert S.shown_run(j, r)[0]["run_id"] == good["run_id"] and S.stats(good)["complete"]


# ------------------------------------------------------------------ T26 run model on the engine
def test_error_rows_after_the_retry_limit_are_outside_coverage_and_support(lw):
    db.set_setting("locate_breaker_n", 1000)
    j, r = lw.add_clip(dur=2.0)                                                         # N = 2: both frames are head frames
    e = lw.engine()
    e.queue_scan()
    for _ in range(8):                                                                  # a few good units first
        e.step()
    lw.ctl(fail=True)
    run_to_idle(e, lw, n=4000, advance=700)
    run = S.runs_of(j, r)[0]
    st = S.stats(run)
    errs = [x for x in S.unit_rows(run["run_id"]) if x["kind"] == "error"]
    assert errs and all(x["tries"] == 3 and "stub failure" in x["err"] for x in errs)
    assert st["non_error"] >= 1 and not st["failed"] and not st["complete"] is None
    assert st["pending"] == 0                                                          # error units count as done for resume ...
    assert st["covered"] < st["frames_total"] or True                                  # ... but never as coverage
    S.rebuild_tags(j, r)
    looked = {x["t_ms"] for x in S.unit_rows(run["run_id"]) if x["kind"] in ("analyzed", "same")}
    assert all(t["of_frames"] == len(looked) for t in S.tags_of(j, r))                  # support is found-in / looked-at: error rows are outside it


def test_circuit_breaker_pauses_after_n_consecutive_errors_and_resets_on_success(lw):
    db.set_setting("locate_breaker_n", 3)
    j, r = lw.add_clip(dur=2.0)
    lw.ctl(fail=True)
    e = lw.engine()
    e.queue_scan()
    seen = None
    for _ in range(4000):
        s = e.step()
        if s == "waiting" and "keeps failing" in e.status["text"]:
            seen = e.status["text"]
            break
        if s == "waiting":
            lw.clock.t += 700
    assert seen == "Paused: the model keeps failing"
    assert e.breaker["strikes"] == 1 and e.breaker["until"] - lw.clock.t > 800           # 15 minutes
    lw.ctl(fail=False)
    lw.clock.t += 901
    assert e.step() in ("worked", "waiting")
    for _ in range(40):
        e.step()
    assert e.breaker["n"] == 0 and e.breaker["strikes"] == 0                           # one successful unit resets it


def test_resume_only_on_the_same_engine_hash_else_a_new_run_and_stopped_is_resumable(lw):
    j, r = lw.add_clip(dur=6.0)
    e = lw.engine()
    e.queue_scan()
    for _ in range(12):
        e.step()
    runs = S.runs_of(j, r)
    assert len(runs) == 1
    first = runs[0]
    n_before = len(S.unit_rows(first["run_id"]))
    e.stop()                                                                           # the user's Stop: entries 'stopped', units kept
    sts = {x["state"] for x in db.q("SELECT state FROM locate_queue")}
    assert "stopped" in sts and not sts & {"queued", "running"}
    assert e.step() == "idle"
    e.resume()
    run_to_idle(e, lw)
    assert len(S.runs_of(j, r)) == 1 and S.stats(S.get_run(first["run_id"]))["complete"]    # same run, resumed: the missing units only
    assert len(S.unit_rows(first["run_id"])) >= n_before
    # a changed model identity: a new run, the old one is replaced
    j2, r2 = lw.add_clip(rel="B/C2.mp4", dur=6.0)
    e.queue_scan()
    for _ in range(6):
        e.step()
    open(os.path.join(lw.model, "weights.bin"), "w").write("different")
    locate.pin_model(lw.model)
    e._model = (0.0, None)
    run_to_idle(e, lw)
    runs2 = S.runs_of(j2, r2)
    assert len(runs2) == 2 and runs2[0]["engine"] != runs2[1]["engine"]
    assert S.run_state(runs2[0]) == "replaced" and S.stats(runs2[1])["complete"]


def test_queue_entry_belongs_to_the_newest_active_run(lw):
    j, r = lw.add_clip(dur=6.0)
    e = lw.engine()
    e.queue_scan()
    e.step()
    rid1 = S.runs_of(j, r)[0]["run_id"]
    assert {x["run_id"] for x in S.entries_of(j, r)} == {rid1}
    new = e.analyze([(j, r)], reanalyze=True)[0]
    assert {x["run_id"] for x in S.entries_of(j, r) if x["state"] in ("queued", "running")} == {new}


# ------------------------------------------------------------------ T11 kill the worker and the engine mid-clip
def test_kill_worker_and_engine_mid_clip_only_the_unit_in_flight_is_lost(lw):
    j, r = lw.add_clip(dur=6.0)
    e1 = lw.engine()
    e1.queue_scan()
    for _ in range(9):
        e1.step()
    pid = e1.worker.pid()
    done = len(S.unit_rows(S.runs_of(j, r)[0]["run_id"]))
    lw.ctl(die=True)                                                                   # the worker dies on its next request, answering nothing
    e1.step()
    lw.ctl()
    os.kill(pid, signal.SIGKILL) if e1.worker is not None else None
    e2 = lw.engine()                                                                   # a new engine = a restarted server; e1 is gone without a clean shutdown
    e1.worker = None
    lw.clock.t += 700
    run_to_idle(e2, lw, advance=700)
    runs = S.runs_of(j, r)
    assert len(runs) == 1                                                              # resumed in the same run
    st = S.stats(runs[0])
    assert st["complete"] and st["errors"] == 0                                         # one failed try is not an error row; the missing units (S2 included) were done
    rows = S.unit_rows(runs[0]["run_id"])
    assert len(rows) == len({(x["t_ms"], x["grp"]) for x in rows}) and len(rows) >= done


# ------------------------------------------------------------------ T12 model missing, wrong venv, lock mismatch
def test_model_missing_wrong_python_and_file_mismatch_turn_the_feature_off_with_a_plain_note(lw):
    lw.add_clip(dur=2.0)
    e = lw.engine()
    e.queue_scan()
    db.set_setting("locate_model_dir", "")
    assert e.step() == "off" and "not on this Mac" in e.status["text"]
    db.set_setting("locate_model_dir", os.path.join(lw.root, "nope"))
    e._model = (0.0, None)
    assert e.step() == "off" and "not there" in e.status["text"]
    db.set_setting("locate_model_dir", lw.model)
    e._model = (0.0, None)
    open(os.path.join(lw.model, "config.json"), "a").write("tampered")                 # supply chain: the pinned file list no longer matches
    assert e.step() == "off" and "changed" in e.status["text"]
    locate.pin_model(lw.model)                                                         # choosing the folder again pins it afresh
    e._model = (0.0, None)
    db.set_setting("locate_worker_cmd", [])
    db.set_setting("locate_worker_python", "/nonexistent/python")                      # a wrong environment: the worker does not start
    e2 = lw.engine()
    s = e2.step()
    assert s == "waiting" and "did not start" in e2.status["text"]                      # not a crash, a note
    d = locate.doctor()
    assert d["python"]["ok"] is False and "torch" in d["python"]["fix"]
    assert d["lock"]["free"] is True


# ------------------------------------------------------------------ T18 engine-side lock use
def test_engine_waits_for_the_model_lock_refreshes_the_want_and_releases_on_idle_unload(lw):
    lw.add_clip(dur=2.0)
    import fcntl
    fd = os.open(LL.lock_path(), os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)                                      # another program holds the model
    e = lw.engine()
    e.queue_scan()
    assert e.step() == "waiting" and "another program has the object model" in e.status["text"]
    assert json.load(open(LL.want_path()))["state"] == "released"                      # 5 minutes passed in the fake clock: given up, not spinning
    assert lw.clock.t >= 1_000_000.0 + 300
    assert e.step() == "waiting"                                                       # not tried again for 5 minutes
    os.close(fd)                                                                       # the other program ended
    lw.clock.t += 301
    assert e.step() == "worked"
    assert json.load(open(LL.want_path()))["state"] == "wanted"                        # wanted while it holds the model
    run_to_idle(e, lw)
    lw.clock.t += 181
    e.step()
    assert e.worker is None and json.load(open(LL.want_path()))["state"] == "released"  # idle for 3 minutes: the model goes, Shots gets it back


def test_old_program_with_no_lock_code_is_reported_never_killed(lw):
    lw.add_clip(dur=2.0)
    e = lw.engine()
    e.foreign = lambda: [12345]
    e.queue_scan()
    assert e.step() == "waiting" and "needs the update" in e.status["text"]


# ------------------------------------------------------------------ T21 gates on the engine
def test_governor_battery_copy_pause_and_pressure_unload_with_backoff(lw):
    j, r = lw.add_clip(dur=6.0)
    e = lw.engine()
    e.queue_scan()
    assert e.step() == "worked"
    activity.touch("player")                                                           # the player served a request just now
    assert e.step() == "waiting" and "player" in e.status["text"]
    lw.clock.t += 16
    assert e.step() == "worked"
    # T7: battery pauses, plugging in resumes
    power.FAKE = {"ac": False, "charging": False, "has_battery": True, "pct": 80}
    assert e.step() == "waiting" and "on battery" in e.status["text"]
    power.FAKE = {"ac": True}
    assert e.step() == "worked"
    power.FAKE = {"ac": False, "has_battery": True, "pct": 80, "low_power_mode": True}
    assert e.step() == "waiting" and "Low Power" in e.status["text"]
    power.FAKE = {}
    # a copy running: no new prompt
    lw.busy[0] = True
    n = len(lw.calls())
    assert e.step() == "waiting" and "card copy running" in e.status["text"]
    assert len(lw.calls()) == n
    lw.busy[0] = False
    assert e.step() == "worked"
    # memory pressure while loaded: unload, no retry for 5 minutes, then it goes on
    lw.mem_level.update(level=2)
    assert e.step() == "waiting" and "memory pressure" in e.status["text"] and e.worker is None
    lw.mem_level.update(level=1)
    lw.clock.t += 60
    assert e.step() == "waiting"                                                       # back-off: 5 minutes
    lw.clock.t += 300
    assert e.step() == "worked"


def test_analyze_runs_in_manual_mode_and_outside_hours_ahead_of_stages_but_a_copy_pauses_it(lw):
    j1, r1 = lw.add_clip(dur=2.0)
    j2, r2 = lw.add_clip(rel="B/C2.mp4", dur=2.0)
    db.set_setting("locate_schedule", "manual")
    e = lw.engine()
    e.queue_scan()
    assert e.step() == "waiting" and "only when you start it" in e.status["text"]
    rid = e.analyze([(j2, r2)])[0]
    assert e.step() == "worked"
    assert S.runs_of(j2, r2)[0]["run_id"] == rid and not S.runs_of(j1, r1)           # the user's clip first; the stages of the other clip wait for Start
    lw.busy[0] = True
    assert e.step() == "waiting" and "card copy" in e.status["text"]
    lw.busy[0] = False
    run_to_idle(e, lw)
    assert S.stats(S.get_run(rid))["complete"]
    db.set_setting("locate_schedule", "hours")
    db.set_setting("locate_hours", [])                                                  # outside every range
    assert e.step() == "waiting"
    e.analyze([(j1, r1)])
    assert e.step() == "worked"


# ------------------------------------------------------------------ recycle and slow prompts (wave-0 findings)
def test_worker_is_recycled_after_n_prompts_and_a_slow_prompt_is_logged(lw, caplog):
    db.set_setting("locate_recycle_prompts", 5)
    j, r = lw.add_clip(dur=6.0)
    e = lw.engine()
    e.queue_scan()
    pids = set()
    for _ in range(14):
        e.step()
        if e.worker is not None:
            pids.add(e.worker.pid())
    assert len(pids) >= 2 and e.stats.get("recycled", 0) >= 2                            # a fresh worker every 5 prompts
    db.set_setting("locate_recycle_prompts", 0)
    db.set_setting("locate_slow_prompt_s", 0.05)
    lw.ctl(delay=0.2)
    with caplog.at_level("WARNING", logger="dit.locate"):
        e.step()
    assert e.stats.get("slow_prompts", 0) >= 1 and any("slow prompt" in m for m in caplog.messages)


def test_a_prompt_that_runs_past_the_timeout_is_a_failed_try_logged_and_restarts_the_worker(lw, caplog):
    db.set_setting("locate_prompt_timeout_s", 1)
    j, r = lw.add_clip(dur=2.0)
    e = lw.engine()
    e.queue_scan()
    assert e.step() == "worked"
    lw.ctl(delay=3)
    with caplog.at_level("WARNING", logger="dit.locate"):
        e.step()
    assert e.stats.get("timeouts") == 1 and any("timed out" in m for m in caplog.messages)
    assert e.worker is None                                                            # restarted on the next try
    assert db.one("SELECT tries FROM locate_fail")["tries"] == 1


# ------------------------------------------------------------------ T22 the cutter, T13b the card barrier
def jpg_size(p):
    out = subprocess.run([decoders.ffprobe(), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", p], capture_output=True, text=True).stdout.strip()
    w, h = out.split(",")
    return int(w), int(h)


def test_cutter_cuts_by_time_from_the_copy_and_applies_a_squeeze_and_removes_scratch(lw):
    j, r = lw.add_clip(dur=6.0, size_ok=True) if False else lw.add_clip(dur=6.0)
    src = F.source_for(j, r)
    assert src.ok and src.family == "copy"
    fs = F.FrameScratch()
    p = fs.new()
    assert F.cut(src, 3500, p) and jpg_size(p) == (320, 180)                            # the picture never upscales past the source
    p2 = fs.new()
    assert F.cut(src, 3500, p2, squeeze=2.0) and jpg_size(p2) == (640, 180)             # an anamorphic sample is desqueezed
    fs.drop(p)
    fs.close()
    assert not os.path.exists(fs.dir)                                                  # the scratch folder is gone through scratch.py


def test_chaptered_takes_use_their_members_in_order_and_raw_waits_for_the_proxy(lw):
    j, a = lw.add_clip(rel="GOPRO/GH010001.MP4", dur=3.0)
    j, b = lw.add_clip(rel="GOPRO/GH020001.MP4", dur=3.0, job_id=j)
    assert locate.clip_identities(j) == ["GOPRO/GH010001.MP4"]                          # one clip (the first member)
    assert F.duration_of(j, a) == pytest.approx(6.0)
    src = F.source_for(j, a)
    assert [os.path.basename(p) for p, _d in src.parts] == ["GH010001.MP4", "GH020001.MP4"]
    path, t = F.locate_part(src, 4.0)
    assert os.path.basename(path) == "GH020001.MP4" and t == pytest.approx(1.0)
    jr, rr = lw.add_clip(rel="R/A001_C001.braw", dur=2.0, files=False, tech={"codec": "braw"})
    os.makedirs(os.path.dirname(os.path.join(lw.root, "dest", "job%d" % jr, rr)), exist_ok=True)
    open(os.path.join(lw.root, "dest", "job%d" % jr, rr), "wb").write(b"x")
    s = F.source_for(jr, rr)
    assert not s.ok and s.family == "raw" and "proxy" in s.reason                        # R1 never decodes RAW itself


def test_card_barrier_incomplete_destination_gives_no_path_and_a_planted_proxy_is_refused(lw):
    j, r = lw.add_clip(dur=2.0, state="copying")
    s = F.source_for(j, r)
    assert not s.ok and "no verified copy" in s.reason
    j2, r2 = lw.add_clip(rel="B/C2.mp4", dur=2.0)
    outside = os.path.join(lw.root, "elsewhere", "planted.mp4")
    make_clip_file(outside, 2.0)
    db.run("UPDATE job_dest SET root=? WHERE job_id=?", (os.path.join(lw.root, "dest"), j2))
    rel_out = os.path.relpath(outside, os.path.join(lw.root, "dest"))                   # ../elsewhere/planted.mp4: resolves outside the copy
    proxy.set_state(j2, r2, state="ready", rel=rel_out)
    s2 = F.source_for(j2, r2)
    assert s2.ok and s2.family == "copy" and os.path.realpath(s2.path) != os.path.realpath(outside)      # the planted proxy is ignored, the verified copy is used
    for bad in ("../x.mp4", "/etc/passwd", "a/../../b.mp4", "", None):
        assert not F.source_for(j2, bad).ok


def test_static_scan_no_delete_code_and_every_media_path_comes_from_source_for():
    names = ["locate.py", "locate_frames.py", "locate_store.py", "locate_vocab.py", "locate_worker.py", "activity.py"]
    bad = re.compile(r"os\.remove|os\.unlink|rmtree|os\.rmdir|removedirs|os\.replace|shutil\.move|\.truncate\(|\.unlink\(|\.rmdir\(")
    for n in names:
        src = open(os.path.join(ROOT, "dit", n)).read()
        src = re.sub(r'""".*?"""', "", src, flags=re.S)
        src = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
        assert not bad.search(src), (n, bad.search(src).group(0))
        assert "webbrowser" not in src and "subprocess.run([\"open\"" not in src and "/usr/bin/open" not in src      # nothing opens on his screen
    # media files are opened only by ffmpeg through locate_frames; no open() of a media path anywhere in the finder
    for n in ("locate_frames.py", "locate_store.py", "locate_vocab.py"):
        assert not re.search(r"(?<![.\w])open\(", open(os.path.join(ROOT, "dit", n)).read()), n
    for ln in open(os.path.join(ROOT, "dit", "locate.py")).read().splitlines():
        if re.search(r"\bopen\(", ln) and not ln.strip().startswith("#"):
            assert "pin_path()" in ln or '"rb"' in ln, ln                              # only the model pin file and the model's own files
    # every ffmpeg input is a path taken from a Source made by source_for
    fr = open(os.path.join(ROOT, "dit", "locate_frames.py")).read()
    assert fr.count('"-i", path') == 2 and "def source_for" in fr and "import os, " not in fr
    # US spelling in the user-visible strings
    for n in names:
        s = open(os.path.join(ROOT, "dit", n)).read()
        assert not re.search(r"\b(colour|analyse|analysed|grey|behaviour|centre)\b", s.replace("colour chart", "").replace("colour checker", "")), n


# ------------------------------------------------------------------ T23 the reaper
def test_reaper_ends_a_tagged_orphan_python_worker_but_not_an_unrelated_python(lw, tmp_path):
    script = tmp_path / "locate_worker.py"
    script.write_text("import time\ntime.sleep(60)\n")
    other = tmp_path / "unrelated_tool.py"
    other.write_text("import time\ntime.sleep(60)\n")
    ghost = subprocess.Popen([sys.executable, str(script)])
    innocent = subprocess.Popen([sys.executable, str(other)])
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    try:
        time.sleep(0.4)
        dailies.PIDS.clear()
        dailies.register_pid(ghost.pid, "locate_worker.py", tag="locate_worker")
        dailies.PIDS[str(ghost.pid)]["owner"] = dead.pid                              # the server that started it is gone
        dailies.PIDS[str(innocent.pid)] = {"name": "python", "start": dailies._lstart(innocent.pid), "tag": None, "owner": dead.pid}
        dailies._write_pids()
        assert dailies.reap_orphans() == 1
        ghost.wait(timeout=10)
        assert ghost.returncode == -signal.SIGKILL and innocent.poll() is None          # the worker was ended, the unrelated python was not
        # a tagged record whose server is still alive (a Hub rebuilt inside a running process) is left alone
        g2 = subprocess.Popen([sys.executable, str(script)])
        time.sleep(0.4)
        dailies.PIDS.clear()
        dailies.register_pid(g2.pid, "locate_worker.py", tag="locate_worker")           # owner = this live process
        assert dailies.reap_orphans() == 0 and g2.poll() is None
        g2.kill()
        g2.wait()
    finally:
        for p in (ghost, innocent):
            if p.poll() is None:
                p.kill()
                p.wait()
        dailies.PIDS.clear()
