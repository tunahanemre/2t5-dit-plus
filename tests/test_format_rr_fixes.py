"""Regression tests for the release-review findings on Format a backup drive (rr-format: format-safety-1,2,3,4,6,7,10 and install-2, plus the atomic write).
Sandbox disk images only (tests/helpers.py), never a real drive."""
import json, os, subprocess, sys, threading
import pytest
from format_rig import Rig, uniq
from dit import atomicfile, audit, config, db, driveformat as df, guard

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def rig(w, monkeypatch):
    r = Rig(w, monkeypatch)
    r.erase_calls = []
    real = df._erase
    def spy(*a, **k):
        r.erase_calls.append(a)
        return real(*a, **k)
    monkeypatch.setattr(df, "_erase", spy)
    return r


# ---- format-safety-4 + install-2: Format fails closed ----------------------------------------------------------------------------------------------
def test_bad_protected_regex_turns_format_off_and_is_logged():
    code = ("import sys, logging; sys.path.insert(0, %r); sys.path.insert(0, %r)\nimport testenv\nlogging.basicConfig(level=logging.ERROR)\n"
            "from dit import driveformat as D\nprint(D.REGEX_BAD, D.lists_missing())") % (ROOT, os.path.join(ROOT, "tests"))
    env = {**os.environ, "DIT_FORMAT_PROTECTED_RE": "^(2T5-"}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[-2:] == ["True", "True"]
    assert "does not compile" in r.stderr


def test_regex_flag_alone_turns_format_off(monkeypatch):
    assert not df.lists_missing()
    monkeypatch.setattr(df, "REGEX_BAD", True)
    assert df.lists_missing()


def test_partly_filled_env_turns_format_off(monkeypatch):
    assert not df.lists_missing()
    monkeypatch.setattr(df, "REQUIRED_SYSTEM", ())                    # the required-name lists were not filled
    assert df.lists_missing()
    monkeypatch.undo()
    monkeypatch.setattr(df, "REQUIRED_EXCLUDED", ())
    assert df.lists_missing()
    monkeypatch.undo()
    for attr, empty in (("PROTECTED_NAMES", ()), ("PROTECTED_UUIDS", frozenset()), ("PROTECTED_SERIAL_PREFIXES", ()), ("_PROTECTED_RES", [])):
        monkeypatch.setattr(df, attr, empty)                           # only the old config lists are left: the format lists are missing
    assert not df.protected_list_empty() and df.lists_missing()
    monkeypatch.undo()
    monkeypatch.setattr(df, "PROTECTED_NAME_RE", "^x")                 # a regex was given but is not in force
    monkeypatch.setattr(df, "_PROTECTED_RES", [])
    assert df.lists_missing()


# ---- format-safety-6 --------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["X\n", "ABCDEFGHIJK\n", "OK\n\n", "A B", "", "é"])
def test_name_with_trailing_newline_is_refused(bad):
    assert not df.NAME_RE.match(bad)
    assert df.NAME_RE.match("OK-1_x")


# ---- atomic write -----------------------------------------------------------------------------------------------------------------------------------
def test_atomic_write_is_safe_for_concurrent_writers_and_leaves_no_temp(tmp_path):
    p = str(tmp_path / "m.json")
    errs = []
    def run(i):
        try:
            for k in range(40):
                atomicfile.write_json(p, {"i": i, "k": k})
        except Exception as e:                                         # noqa
            errs.append(e)
    ts = [threading.Thread(target=run, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errs == []
    assert "i" in json.load(open(p))
    assert os.listdir(str(tmp_path)) == ["m.json"]
    assert oct(os.stat(p).st_mode & 0o777) == "0o644"


# ---- format-safety-10 -------------------------------------------------------------------------------------------------------------------------------
def test_checked_is_refused_while_a_format_is_active_and_needs_who(rig):
    rig.fmt.active = "some-session"
    with pytest.raises(df.FormatError) as e:
        rig.fmt.checked({"who": "Tester Ann"})
    assert e.value.code == "format_busy"
    rig.fmt.active = None
    with pytest.raises(df.FormatError) as e:
        rig.fmt.checked({})
    assert e.value.code == "who"
    assert rig.fmt.checked({"who": "Tester Ann"})["ok"] is True


# ---- format-safety-1: live scan even when the index was empty ---------------------------------------------------------------------------------------
def test_files_copied_after_an_empty_review_stop_the_erase(rig):
    name = uniq("FE")
    mp = rig.drive(name, mb=64)
    pub = rig.review(mp)
    assert pub["state"] == "ready", pub
    armed = rig.arm(pub, uniq())
    f = rig.put(mp, "late/clip.bin", 4000)                              # copied in Finder after the index finished
    done = rig.go(pub, armed)
    assert done["state"] == "failed", done
    assert rig.erase_calls == []
    assert os.path.getsize(f) == 4000


def test_an_empty_drive_still_formats(rig):
    mp = rig.drive(uniq("FE"), mb=64)
    pub, done, new = rig.format(mp)
    assert done["state"] == "done", (done["message"], done["refusals"])


# ---- format-safety-2: busy checks again right before diskutil ---------------------------------------------------------------------------------------
def test_a_job_that_starts_during_the_scan_stops_the_erase(rig, monkeypatch):
    mp = rig.drive(uniq("FB"), mb=64)
    pub = rig.review(mp)
    assert pub["state"] == "ready", pub
    armed = rig.arm(pub, uniq())
    pid = rig.project()
    jid = rig.job(pid, state="running")
    did = rig.vol(mp)["drive_id"]
    real = rig.fmt.rd.scan_totals
    def scan(m):
        out = real(m)
        db.run("INSERT OR REPLACE INTO job_dest(job_id,role,drive_id,root,state,rel_dir) VALUES(?,?,?,?,?,?)", (jid, "A", did, mp, "copying", "Day01"))   # a copy starts while the archive scan ran
        return out
    monkeypatch.setattr(rig.fmt.rd, "scan_totals", scan)
    done = rig.go(pub, armed)
    assert done["state"] == "failed", done
    assert rig.erase_calls and not any("drive_format_started" == a for a in rig.audit_actions())
    assert os.path.isdir(mp)


def test_job_start_skips_a_drive_under_format(rig):
    mp = rig.drive(uniq("FH"), mb=64)
    v = rig.vol(mp)
    h = rig.w.hub.hold_format([mp], [v.get("whole_disk")])
    try:
        assert rig.w.hub.format_held(mp, v)
    finally:
        rig.w.hub.release_format(h, grace=0)
    # the job-start path consults the same hold: see Hub.schedule (conn loop and the Drive copy)
    src = open(os.path.join(ROOT, "dit", "chain.py")).read()
    assert src.count("self.format_held(v[\"mount\"], v)") >= 1 and "self.format_held(dv[\"mount\"], dv)" in src


# ---- format-safety-3: no unmount probe on a drive already known busy --------------------------------------------------------------------------------
def test_no_unmount_probe_when_a_job_is_known_to_use_the_drive(rig, monkeypatch):
    mp = rig.drive(uniq("FP"), mb=64)
    calls = []
    monkeypatch.setattr(rig.fmt.rd, "unmount_probe", lambda *a, **k: calls.append(a) or ("ok", ""))
    monkeypatch.setattr(df, "_in_use_job", lambda ctx, f: True)
    res = df.evaluate(rig.fmt, rig.vol(mp), rig.fmt.rd, probe_busy=True, with_index=False)
    assert "in_use_job" in [h["code"] for h in res["hits"]]
    assert calls == []


# ---- format-safety-7: a late second arm cannot re-arm ---------------------------------------------------------------------------------------------
def test_a_late_second_arm_is_stale(rig, monkeypatch):
    mp = rig.drive(uniq("FA"), mb=64)
    pub = rig.review(mp)
    assert pub["state"] == "ready", pub
    real = df.evaluate
    def evaluate(*a, **k):
        r = real(*a, **k)
        rig.fmt._get(pub["session"]).state = "running"                 # the first arm already ran while this one was still evaluating
        return r
    monkeypatch.setattr(df, "evaluate", evaluate)
    with pytest.raises(df.FormatError) as e:
        rig.arm(pub, uniq())
    assert e.value.code == "stale"
    assert rig.fmt._get(pub["session"]).state == "running"
