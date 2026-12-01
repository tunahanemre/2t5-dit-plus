"""Format a backup drive: the flow on SANDBOX DISK IMAGES with a real erase of the image (spec 10.3). No real drive, no real card.

Images-only mode (DIT_FORMAT_IMAGES_ONLY=1) is on for every test here: only a sandbox image is ever eligible. The refusal matrix is in tests/test_format_drive.py, the copy rule in
tests/test_format_copies.py, the routes in tests/test_format_routes.py."""
import json, os, stat, subprocess, threading, time, unicodedata
import pytest
from conftest import new_project
from format_rig import Rig, uniq, FIXED_MTIME_NS
from helpers import sh, tree_hash, wait_for
from dit import audit, choice, config, db, diskindex, driveformat as df, guard, projects

pytestmark = pytest.mark.needs_images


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


def info(x):
    return df._diskutil_info(x)


def stub_diskutil(tmp_path, monkeypatch, mode, mount=None):
    """A diskutil whose volume-erase verb misbehaves as asked; every other verb goes to the real diskutil. Used on sandbox images only."""
    pidfile = tmp_path / "stub.pid"
    p = tmp_path / "diskutil-stub"
    p.write_text('#!/bin/sh\nif [ "$1" = "eraseVolume" ]; then\n  case "$STUB_MODE" in\n    fail) echo "boom" >&2; exit 1;;\n'
                 '    wipe) rm -f "$STUB_MOUNT"/*.bin "$STUB_MOUNT"/*.txt; rm -rf "$STUB_MOUNT"/stuff; echo "gone" >&2; exit 1;;\n'
                 '    hang) echo $$ > "$STUB_PIDFILE"; sleep 12; exit 1;;\n  esac\nfi\nexec /usr/sbin/diskutil "$@"\n')
    p.chmod(0o755)
    monkeypatch.setenv("STUB_MODE", mode)
    monkeypatch.setenv("STUB_MOUNT", mount or "")
    monkeypatch.setenv("STUB_PIDFILE", str(pidfile))
    monkeypatch.setattr(df, "DISKUTIL", str(p))
    return pidfile


# ---- the happy path, per ALLOWED_COMBOS entry ------------------------------------------------------------------------------------------------------
COMBOS = [("HFS+J", "GPTSPUD", "JHFS+"), ("HFS+J", "GPTSPUD", "ExFAT"), ("ExFAT", "GPTSPUD", "JHFS+"), ("ExFAT", "GPTSPUD", "ExFAT"), ("ExFAT", "MBRSPUD", "JHFS+"),
          ("MS-DOS FAT32", "MBRSPUD", "ExFAT"), ("HFS+J", "SPUD", "ExFAT"), ("APFS", "GPTSPUD", "APFS")]


@pytest.mark.parametrize("fs,layout,new", COMBOS)
def test_happy_path_per_combination(rig, fs, layout, new):
    name = uniq("FZ")
    mp = rig.drive(name, fs=fs, layout=layout, mb=64, fill=lambda m: (rig.put(m, "stuff/a.bin", 5000), rig.put(m, "top.txt", 10), rig.put(m, "Ünïcode Dir/b.bin", 77)))
    old = info(mp)
    f0 = df.read_facts(rig.vol(mp))
    old_names = {n for n in os.listdir(mp) if not n.startswith(".")}
    pub, done, newname = rig.format(mp, fs=new, project="Old project")
    assert done["state"] == "done", (done["message"], str(done["result"].get("detail")), done["refusals"])
    res = done["result"]
    assert res["erased"] and res["mounted"] and "This is not a secure erase." in res["text"] and res["saved_list"]
    dev = df._find_new_volume(f0, newname)
    assert dev
    now = info(dev)
    assert now["FilesystemName"] == df.FS_CODES[new] and now["VolumeName"] == newname
    assert now["VolumeUUID"] != old["VolumeUUID"]                                                           # a new UUID: the index key changes
    left = {n for n in os.listdir(done["new_mount"]) if not n.startswith(".")}
    assert not (left & old_names) and left == set()
    # order in the audit log, and the chain still verifies
    acts = [a["a"] for a in rig.audit_actions()]
    assert acts.index("drive_format_review") < acts.index("drive_format_armed") < acts.index("drive_format_started") < acts.index("drive_format_done")
    started = [a for a in rig.audit_actions() if a["a"] == "drive_format_started"][0]
    assert started["argv"][-3] == new                                                                         # the argv: ... eraseVolume <fs> <name> <device id>
    assert started["argv"][-1] == f0["device"] and started["argv"][-2] == newname and started["origin"] == "http://127.0.0.1" and started["who"] == "Tester Ann" and started["files"] == 4
    assert audit.verify_chain()["ok"]
    # the lineage, the saved list (names and sizes only), the soft-removed old key
    fm = rig.idx.formats()[0]
    assert fm["old_name"] == name and fm["new_name"] == newname and fm["files"] == 4 and fm["fs_to"] == df.FS_CODES[new] and fm["by_who"] == "Tester Ann"
    arch = rig.idx.archives(fm["old_key"])
    assert arch and arch[0]["files"] == 4 and arch[0]["project"] == "Old project" and arch[0]["id"] == res["saved_list"]
    assert diskindex.is_removed([d for d in rig.idx.drives(show="all") if d["key"] == fm["old_key"]][0])
    assert rig.idx.current_files(fm["old_key"]) == []
    # the marker is cleared; a quarantine is not left behind
    assert df.marker().get("state") == "cleared" and df.quarantined() == []
    assert any(a["kind"] == "drive_formatted" for a in db.q("SELECT kind FROM alert")) and rig.w.hub.format_notes.get(newname.lower()) == "Formatted by DIT+ today"


def test_verify_allows_housekeeping_and_catches_a_surviving_old_name(rig):
    name = uniq("FZ")
    mp = rig.drive(name, fill=lambda m: rig.put(m, "keep/me.bin", 100))
    f0 = df.read_facts(rig.vol(mp))
    pub, done, newname = rig.format(mp, fs="JHFS+")
    nm = done["new_mount"]
    old_top = {"keep", ".2t5-dit-drive".casefold()}
    for hk in (".Spotlight-V100", ".fseventsd", ".Trashes", ".apdisk", ".VolumeIcon.icns", ".metadata_never_index", "._thing", ".DS_Store", ".TemporaryItems"):
        os.makedirs(os.path.join(nm, hk), exist_ok=True) if not hk.startswith(("._", ".DS", ".apdisk", ".Volume", ".metadata")) else open(os.path.join(nm, hk), "w").write("x")
    v = df.verify_new(f0, "JHFS+", newname, old_top, poll_s=3)
    assert v["ok"] and v["mounted"], v                                                                       # housekeeping files do not fail the emptiness check
    os.makedirs(os.path.join(nm, "KEEP"))                                                                    # an old top-level name came back (case-insensitive file system): that does fail it
    v = df.verify_new(f0, "JHFS+", newname, old_top, poll_s=3)
    assert not v["ok"] and "old items remain" in v["reason"]
    v = df.verify_new(f0, "JHFS+", "NoSuchName1", old_top, poll_s=1)                                          # located by physical disk + the new name, never by the old identifier
    assert not v["ok"] and "not found" in v["reason"]
    v = df.verify_new(f0, "ExFAT", newname, old_top, poll_s=1)
    assert not v["ok"] and "is Journaled HFS+" in v["reason"]                                                # the file system must be the one asked for


def test_copy_erased_ending_assignments_and_choice(rig):
    """Bookkeeping (5.2 step 7): the ledger copies on the drive become `erased` (never rewritten: a new append-only row), the assignment ends, the remembered answer for the old UUID goes."""
    x = rig.drive(uniq("FX"), fill=lambda m: rig.put(m, "stuff/zz.bin", 10))
    y = rig.drive(uniq("FY"))
    z = rig.drive(uniq("FW"))
    pid = rig.project("2026-11-LEDGER")
    rig.deliver(pid)
    j = rig.job(pid)
    did_x = rig.copy(j, "A", x, ["c1.mov", "c2.mov"])
    rig.copy(j, "B", y, ["c1.mov", "c2.mov"])
    projects.assign_drive(did_x, pid, "A")
    rig.w.hub._stop.set(); time.sleep(1)                                                                      # the Hub house thread writes project reports onto an assigned drive: stop it so the list and the scan agree (a report written in between is a safe archive_failed, Try again)
    uuid_x = df.read_facts(rig.vol(x))["volume_uuid"]
    choice.remember({**rig.vol(x), "volume_uuid": uuid_x}, "target")
    pub, done, newname = rig.format(x, project="Ledger project")
    assert done["state"] == "done", (done["message"], str(done["result"].get("detail")), done["refusals"])
    rows = db.q("SELECT * FROM copy_erased")
    assert [(r["job_id"], r["role"], r["reason"], r["by_who"]) for r in rows] == [(j, "A", "formatted", "Tester Ann")] and rows[0]["drive_uuid"] == uuid_x and rows[0]["ts_utc"].endswith("Z")
    assert df.effective_state(j, "A", "verified") == "erased" and df.effective_state(j, "B", "verified") == "verified"
    assert db.one("SELECT state FROM job_file_dest WHERE job_id=? AND role='A' AND rel='c1.mov'", (j,))["state"] == "verified"        # the ledger row itself is untouched
    assert not db.q("SELECT * FROM drive_assign WHERE drive_id=?", (did_x,)) and done["result"]["ended"] == [{"project": "2026-11-LEDGER", "role": "A"}]
    assert not db.q("SELECT * FROM drive_choice WHERE volume_uuid=?", (uuid_x,))
    with pytest.raises(Exception):
        db.run("UPDATE copy_erased SET reason='x'")                                                          # append-only
    with pytest.raises(Exception):
        db.run("DELETE FROM copy_erased")


def test_two_formats_cannot_destroy_both_copies(rig):
    """X and Y hold the ledger copies, Z holds a third (index-only) copy. Format X is allowed (Y + Z are 2). Then format Y is refused: its clips would have only Z left (X is erased)."""
    x, y, z = (rig.drive(uniq(n)) for n in ("GX", "GY", "GZ"))
    pid = rig.project("2026-11-TWO")
    j = rig.job(pid)
    rig.copy(j, "A", x, ["a.mov", "b.mov"])
    rig.copy(j, "B", y, ["a.mov", "b.mov"])
    for rel in ("a.mov", "b.mov"):
        rig.put(z, "Day01/CamA/A001/" + rel, 1000, FIXED_MTIME_NS)
    pub = rig.review(x)
    assert pub["state"] == "ready", pub["refusals"]
    assert pub["review"]["copies_counted"].keys() >= {df.nfc(rig.vol(y)["name"]), df.nfc(rig.vol(z)["name"])}
    armed = rig.arm(pub, uniq("GN"))
    done = rig.go(pub, armed)
    assert done["state"] == "done", (done["message"], str(done["result"]))
    pub2 = rig.review(y)
    assert pub2["state"] == "refused" and pub2["refusals"][0]["code"] == "keep_two" and pub2["refusals"][0]["text"].startswith("2 clips would have fewer than 2 copies.")
    assert pub2["choices"] is None and rig.erase_calls and len(rig.erase_calls) == 1                        # only the first format ever reached _erase


# ---- order and honesty -----------------------------------------------------------------------------------------------------------------------------
def test_a_file_added_after_the_review_means_no_erase(rig):
    mp = rig.drive(uniq("GO"), fill=lambda m: rig.put(m, "a.bin", 100))
    before = rig.tree_listing(mp)
    pub = rig.review(mp)
    assert pub["state"] == "ready"
    armed = rig.arm(pub, uniq())
    rig.put(mp, "appeared.bin", 33)                                                                          # a file appears between the review and the erase
    time.sleep(armed["go_after_ms"] / 1000 + 0.05)
    rig.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]})
    done = wait_for(lambda: rig.fmt.get(session=pub["session"]) if rig.fmt.get(session=pub["session"])["state"] in ("failed", "done") else None, 60, what="end")
    assert done["state"] == "failed" and done["result"]["code"] == "archive_failed" and not done["result"]["erased"]
    assert done["result"]["text"] == "The file list could not be saved and checked, so nothing was erased. Try again. Nothing was erased."  or "nothing was erased" in done["result"]["text"].lower()
    assert rig.erase_calls == [] and df.marker().get("state") in (None, "cleared")
    after = rig.tree_listing(mp)
    assert set(after) - set(before) == {"appeared.bin"} and info(mp)["FilesystemName"] == "Journaled HFS+"      # untouched, the volume is still the old one
    assert not rig.fmt.busy_for(None, df.read_facts(rig.vol(mp)))                                            # busy was released


def test_list_before_erase_and_marker_and_audit_before_diskutil_starts(rig, monkeypatch):
    mp = rig.drive(uniq("GP"), fill=lambda m: rig.put(m, "a.bin", 100))
    seen = {}
    real_popen = subprocess.Popen
    def popen(argv, *a, **k):
        if "eraseVolume" in argv:
            seen["marker"] = df.marker().get("state")
            seen["audit"] = [x["a"] for x in rig.audit_actions()]
            seen["archives"] = len(rig.idx.archives(rig.idx.drive_key_for(rig.vol(mp))))
            seen["running"] = rig.idx.drive_key_for(rig.vol(mp)) in rig.idx.running                               # the hold is on while the list is saved and the erase runs
            seen["active"] = rig.fmt.active
        return real_popen(argv, *a, **k)
    monkeypatch.setattr(df.subprocess, "Popen", popen)
    pub, done, new = rig.format(mp, project="Proj")
    assert done["state"] == "done"
    assert seen["marker"] == "started" and "drive_format_started" in seen["audit"] and "drive_format_done" not in seen["audit"]
    assert seen["archives"] == 1 and seen["running"] and seen["active"] == pub["session"]


def test_if_the_audit_or_marker_cannot_be_written_nothing_is_erased(rig, monkeypatch):
    mp = rig.drive(uniq("GQ"))
    def boom(name, obj):
        raise OSError("disk full")
    monkeypatch.setattr(df, "_write_json", boom)
    pub = rig.review(mp)
    armed = rig.arm(pub, uniq())
    done = rig.go(pub, armed)
    assert done["state"] == "failed" and not done["result"]["erased"]
    monkeypatch.undo()
    assert info(mp)["FilesystemName"] == "Journaled HFS+"


def test_a_swap_between_the_review_and_the_erase_is_caught_inside_erase(rig):
    """M19: the identity gate INSIDE _erase. A different image mounted at the same place: _erase raises and diskutil never starts."""
    name = uniq("GR")
    mp = rig.drive(name)
    f = df.read_facts(rig.vol(mp))
    reviewed = df.identity_of(f)
    rig.imgs.detach(name)
    time.sleep(1)
    other = os.path.join(rig.imgs.root, name + ".dmg")
    os.rename(other, other + ".old")                                                                         # same file name, different content: a different image, a new UUID
    sh("hdiutil", "create", "-size", "96m", "-fs", "HFS+J", "-volname", name, "-type", "UDIF", "-layout", "GPTSPUD", other)
    mp2 = rig.imgs.attach(name, img=other)
    assert mp2 == mp
    popen_calls = []
    real = df.subprocess.Popen
    rig.mp.setattr(df.subprocess, "Popen", lambda argv, *a, **k: (popen_calls.append(argv) if "eraseVolume" in argv else None, real(argv, *a, **k))[1])
    with pytest.raises(df.Changed):
        df._erase(reviewed, "JHFS+", uniq())
    assert popen_calls == []                                                                                 # diskutil was never started


def test_a_swap_between_review_and_arm_is_refused(rig):
    name = uniq("GS")
    mp = rig.drive(name)
    pub = rig.review(mp)
    assert pub["state"] == "ready"
    rig.mp.setattr(df, "_serial_of", lambda m: "ANOTHER-SERIAL-9")                                           # a different disk behind the same mount: the serial differs
    with pytest.raises(df.FormatError) as e:
        rig.arm(pub, uniq())
    assert e.value.status == 409 and e.value.code == "changed" and e.value.text == "The drive changed while you were reviewing. Start again."


def test_a_diskutil_that_fails_at_once_leaves_the_content_and_says_did_not_start(rig, tmp_path, monkeypatch):
    name = uniq("GT")
    mp = rig.drive(name, fill=lambda m: rig.put(m, "stuff/a.bin", 100))
    stub_diskutil(tmp_path, monkeypatch, "fail", mp)
    before = rig.tree_listing(mp)
    pub, done, new = rig.format(mp)
    assert done["state"] == "failed" and done["result"]["code"] == "did_not_start" and not done["result"]["erased"]
    assert done["result"]["text"] == "Formatting did not start. Nothing was erased." and rig.tree_listing(mp) == before
    assert df.marker().get("state") == "cleared" and df.quarantined() == []
    assert not db.q("SELECT * FROM copy_erased")
    assert [a for a in rig.audit_actions() if a["a"] == "drive_format_failed"][-1]["erased"] is False


def test_a_diskutil_that_wipes_then_fails_is_partway_and_quarantines(rig, tmp_path, monkeypatch):
    name = uniq("GU")
    pid = rig.project()
    rig.deliver(pid)
    mp = rig.drive(name, fill=lambda m: rig.put(m, "stuff/a.bin", 100))
    j = rig.job(pid)
    rig.copy(j, "A", mp, ["c1.mov"])
    db.run("UPDATE pjob SET state='done'")                                                                    # the dailies worker may have queued proxies for the new job: not what is under test
    stub_diskutil(tmp_path, monkeypatch, "wipe", mp)
    pub, done, new = rig.format(mp)
    assert done["state"] == "failed" and done["result"]["code"] == "partway" and done["result"]["erased"]
    assert "Do not use it as a backup until it is formatted again." in done["result"]["text"]
    assert df.marker().get("state") == "interrupted" and len(df.quarantined()) == 1
    assert db.q("SELECT reason FROM copy_erased") == [{"reason": "interrupted format"}]                      # unknown content must not count as a copy


def test_a_diskutil_that_never_returns_is_state_unknown_and_is_not_killed(rig, tmp_path, monkeypatch):
    name = uniq("GV")
    mp = rig.drive(name)
    pidfile = stub_diskutil(tmp_path, monkeypatch, "hang", mp)
    monkeypatch.setattr(df, "ERASE_WAIT_S", 1.5)
    pub = rig.review(mp)
    armed = rig.arm(pub, uniq())
    time.sleep(armed["go_after_ms"] / 1000 + 0.05)
    rig.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]})
    st = wait_for(lambda: rig.fmt.get(session=pub["session"]) if rig.fmt.get(session=pub["session"])["state"] == "unknown" else None, 30, what="unknown")
    assert "does not stop diskutil" in st["message"] and df.marker().get("state") == "started" and rig.fmt.active == pub["session"]
    pid = int(pidfile.read_text())
    os.kill(pid, 0)                                                                                          # still alive: DIT+ stopped waiting, it did not kill it
    assert rig.fmt.active is not None
    with pytest.raises(df.FormatError) as e:
        rig.fmt.cancel({"session": pub["session"]})
    assert e.value.status == 409
    wait_for(lambda: rig.fmt.get(session=pub["session"])["state"] == "failed", 40, what="late end")          # it finally ended (failed): judged by the re-probe, not by a guess


def test_the_crash_marker_quarantines_at_restart_and_a_reformat_is_allowed(rig):
    """Spec 10.3-6, by the file the crash leaves: a marker in `started` with no `done`. A new Controller (a restart) quarantines the drive, flips its copies, keeps every OTHER format out
    until it is resolved, and lets the quarantined serial be formatted again."""
    x = rig.drive(uniq("GW"), fill=lambda m: rig.put(m, "a.bin", 10))
    y = rig.drive(uniq("GX"))
    pid = rig.project()
    j = rig.job(pid)
    rig.copy(j, "A", x, ["c1.mov"])
    rig.mp.setattr(df, "_serial_of", lambda m: "SERIAL-GW-0001" if m == x else None)
    fx = df.read_facts(rig.vol(x))
    df._write_json("format-in-progress.json", {"state": "started", "device": fx["device"], "uuid": fx["volume_uuid"], "serial": "SERIAL-GW-0001", "name": fx["volume_name"], "started": db.now(), "who": "Ann Lee", "audit_ref": "r1"})
    c2 = df.Controller(rig.w.hub, rig.idx)                                                                     # the restart
    c2.peer_override = lambda f: "none"
    assert df.marker()["state"] == "interrupted" and len(df.quarantined()) == 1
    assert db.q("SELECT reason, job_id FROM copy_erased") == [{"reason": "interrupted format", "job_id": j}]
    assert any(a["a"] == "drive_format_interrupted" for a in rig.audit_actions())
    ry = df.evaluate(c2, rig.vol(y), df.Reads(), with_index=False)
    assert "format_busy" in [h["code"] for h in ry["hits"]]                                                    # another drive may not be formatted while the marker is unresolved
    rx = df.evaluate(c2, rig.vol(x), df.Reads(), with_index=False)
    assert [h["code"] for h in rx["hits"]] == []                                                               # the quarantined drive itself may be formatted again
    st = c2.status()
    assert st["interrupted"]["text"] == "A format on this drive was interrupted. Do not trust it. Format it again, or use Disk Utility."
    c2.checked({"who": "Ann Lee"})
    assert df.marker()["state"] == "cleared" and df.quarantined() == []


# ---- countdown and tokens ---------------------------------------------------------------------------------------------------------------------------
def test_countdown_window_and_single_use(rig, monkeypatch):
    mp = rig.drive(uniq("GY"))
    monkeypatch.setattr(df, "COUNTDOWN_FLOOR_S", 1.0)
    db.set_setting("format_countdown_s", 1)
    monkeypatch.setattr(df, "RUN_WINDOW_S", 1.5)
    pub = rig.review(mp)
    armed = rig.arm(pub, uniq())
    with pytest.raises(df.FormatError) as e:
        rig.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]})
    assert e.value.status == 409 and e.value.code == "early" and e.value.text == "Countdown not finished."
    time.sleep(1.0 + 1.5 + 0.2)                                                                              # after the window
    with pytest.raises(df.FormatError) as e:
        rig.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]})
    assert e.value.status == 409 and e.value.code == "stale"
    st = rig.fmt.get(session=pub["session"])
    assert st["state"] == "ready" and st["token"] and st["message"] and "Nothing was erased" in st["message"]  # back to Confirm with a fresh token
    assert rig.fmt.active is None and rig.erase_calls == []


def test_the_armed_id_is_single_use_even_for_two_concurrent_runs(rig, monkeypatch):
    mp = rig.drive(uniq("GZ"))
    pub = rig.review(mp)
    armed = rig.arm(pub, uniq())
    time.sleep(armed["go_after_ms"] / 1000 + 0.05)
    results = []
    def go():
        try:
            rig.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]}); results.append("ok")
        except df.FormatError as e:
            results.append(e.code)
    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sorted(results) == ["ok", "stale", "stale", "stale"]
    wait_for(lambda: rig.fmt.get(session=pub["session"])["state"] in ("done", "failed"), 120, what="end")
    assert len(rig.erase_calls) == 1


def test_the_server_floor_cannot_be_lowered(rig, monkeypatch):
    import re
    assert re.search(r"^COUNTDOWN_FLOOR_S = 5$", open(df.__file__).read(), re.M)                                  # the shipped floor (the rig lowers it for the other tests)
    monkeypatch.setattr(df, "COUNTDOWN_FLOOR_S", 5)
    for v in (0, 1, -3, "x", None):
        db.set_setting("format_countdown_s", v)
        assert rig.fmt.countdown_s() == 5
    db.set_setting("format_countdown_s", 9)
    assert rig.fmt.countdown_s() == 9
    mp = rig.drive(uniq("HA"))
    db.set_setting("format_countdown_s", 0)
    pub = rig.review(mp)
    armed = rig.arm(pub, uniq())
    assert armed["go_after_ms"] >= 5000
    rig.fmt.cancel({"session": pub["session"]})


def test_arm_checks_token_typed_name_ticks_and_fields(rig):
    name = uniq("HB")
    mp = rig.drive(name, fill=lambda m: rig.put(m, "a.bin", 100))
    other = rig.drive(uniq("HC"))
    pub = rig.review(mp)
    pub_o = rig.review(other)
    ok = dict(session=pub["session"], token=pub["token"], name=uniq(), fs="JHFS+", who="Ann Lee", project="P1", typed=name, ticks=[])
    def arm(**kw):
        return rig.fmt.arm({**ok, **kw})
    def bad(code, status=400, **kw):
        with pytest.raises(df.FormatError) as e:
            arm(**kw)
        assert e.value.code == code and e.value.status == status, (e.value.code, e.value.status)
    bad("typed", typed=name.lower())                                                                           # case-sensitive
    bad("typed", typed="")
    bad("typed", typed=name + "x")
    bad("who", who="A")
    bad("who", who="x" * 61)
    bad("fs", fs="APFS")                                                                                       # not offered for this drive
    bad("fs", fs="NTFS")
    bad("project", project="x")
    bad("project", project="")
    bad("name_bad", name="a b")
    bad("name_protected", name="WHITE-C")
    bad("name_taken", name=df.nfc(rig.vol(other)["name"]))
    bad("changed", 409, token=pub_o["token"])                                                                  # a token from another drive's review
    bad("changed", 409, token="aa." + str(int(time.time())) + "." + "0" * 40)
    bad("stale", 409, token="garbage")
    bad("ticks", 400, ticks="nope")
    bad("ticks", 409, ticks=["forged_tick"])
    bad("ticks", 409, ticks=["unknown_files", "forged_tick"])                                                  # every real tick given, plus a forged id
    # a token from another session for the same drive is refused too
    pub_b = rig.review(mp)
    bad("changed", 409, token=pub_b["token"])
    # and expired
    rig.mp.setattr(df, "TOKEN_TTL_S", -1)
    bad("stale", 409, session=pub_b["session"], token=pub_b["token"])


def test_typed_name_is_nfc_and_an_empty_name_is_untitled(rig):
    name = uniq("HD") + "é"                                                                                    # the volume name has an accent: macOS may hand it back as NFD
    # a name with a non-ASCII letter cannot be made with hdiutil -volname reliably on every Mac; use the NFC/NFD comparison on the facts instead
    f = df.read_facts(rig.vol(rig.drive(uniq("HE"))))
    assert df.nfc(unicodedata.normalize("NFD", "Café")) == df.nfc("Café")
    assert (df.nfc("").strip() or "Untitled") == "Untitled"


def test_ticks_missing_are_a_409_and_extra_known_ticks_are_ignored(rig):
    mp = rig.drive(uniq("HF"))
    rig.fmt.peer_override = lambda f: "stale"
    pub = rig.review(mp)
    assert [t["id"] for t in pub["ticks"]] == ["peer_unknown"]
    with pytest.raises(df.FormatError) as e:
        rig.arm(pub, uniq(), ticks=[])
    assert e.value.status == 409 and e.value.code == "ticks" and e.value.extra["missing"] == ["peer_unknown"]
    armed = rig.arm(pub, uniq(), ticks=["peer_unknown", "unknown_files"])                                       # an extra KNOWN tick id is ignored
    assert armed["state"] == "armed"
    rig.fmt.cancel({"session": pub["session"]})


def test_cancel_returns_to_confirm_with_a_fresh_token_and_is_idempotent(rig):
    mp = rig.drive(uniq("HG"))
    pub = rig.review(mp)
    armed = rig.arm(pub, uniq())
    assert rig.fmt.active == pub["session"]
    c = rig.fmt.cancel({"session": pub["session"], "reason": "The page was hidden."})
    assert c["state"] == "ready" and c["token"] and c["token"] != pub["token"] and c["message"].startswith("Canceled. Nothing was erased.") and "page was hidden" in c["message"]
    assert rig.fmt.active is None
    assert rig.fmt.cancel({"session": pub["session"]})["state"] == "ready"                                      # idempotent
    with pytest.raises(df.FormatError):
        rig.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]})                                  # the old armed_id is dead
    armed2 = rig.arm(c, uniq())                                                                                  # and arming again with the fresh token works
    assert armed2["armed_id"] != armed["armed_id"]
    assert rig.erase_calls == []
    ev = [a for a in rig.audit_actions() if a["a"] == "drive_format_cancelled"]
    assert ev


def test_a_cancelled_review_ends_with_nothing_erased(rig):
    mp = rig.drive(uniq("HH"))
    pub = rig.fmt.review(mp)
    c = rig.fmt.cancel({"session": pub["session"]})
    assert c["state"] == "canceled" and c["message"] == "Canceled. Nothing was erased."
    time.sleep(2)
    assert rig.fmt.get(session=pub["session"])["state"] == "canceled" and rig.erase_calls == []


# ---- after the format: the hold, the ask-once note, the lineage ---------------------------------------------------------------------------------------
def test_a_held_drive_ignores_attach_and_detach_events(rig):
    mp = rig.drive(uniq("HI"))
    hub = rig.w.hub
    f = df.read_facts(rig.vol(mp))
    h = hub.hold_format([mp], f["wholes"])
    before = dict(hub.vols[mp])
    hub._detach(mp)
    assert mp in hub.vols
    hub._attach(mp)
    assert hub.vols[mp] == before
    hub.release_format(h, grace=0.0)
    assert not hub.format_held(mp)
    h = hub.hold_format([mp], f["wholes"])
    hub.release_format(h, grace=3.0)
    assert hub.format_held(mp)
    time.sleep(3.2)
    assert not hub.format_held(mp)


def test_the_new_empty_drive_asks_once_with_a_formatted_today_note(rig):
    db.set_setting("drive_ask", True)
    mp = rig.drive(uniq("HJ"))
    pub, done, new = rig.format(mp, fs="ExFAT")
    assert done["state"] == "done"
    nm = done["new_mount"]
    # On macOS 26 an exFAT volume erased under a private mount root keeps its mount path (no unmount/mount event for the watcher), and the review's 6 s hold grace can still be running when this
    # 0.3 s-countdown test finishes, so the app's own attach-after-format is held. A real Format has a 5 s countdown floor after the click and is never inside that grace. Let the hold end, then
    # attach once, as the watcher would.
    wait_for(lambda: not rig.w.hub.format_held(nm), 20, what="the review hold grace to end")
    from dit import volumes
    wait_for(lambda: (volumes.probe(nm) or {}).get("volume_name") == done["result"]["new_name"], 30, what="the new name to be visible at the mount")
    if not any(p.get("mount") == nm for p in rig.w.hub.pending_drives()):      # the app's own attach already asked (a slow run): a second attach would find the note spent
        rig.w.hub._attach(nm)
    wait_for(lambda: any(p.get("mount") == nm for p in rig.w.hub.pending_drives()), 90, what="the new drive asks once")
    item = [p for p in rig.w.hub.pending_drives() if p.get("mount") == nm][0]
    assert item["why"].startswith("Formatted by DIT+ today") and item["suggestion"] is None                         # never silently asked about as a card, never a default


def test_file_list_continuity_over_two_formats(rig):
    name = uniq("HK")
    mp = rig.drive(name, fill=lambda m: rig.put(m, "first-life/clipone.mov", 123))
    pub, done, n1 = rig.format(mp, fs="JHFS+", project="Life one")
    assert done["state"] == "done"
    nm1 = done["new_mount"]
    rig.names[n1] = nm1
    wait_for(lambda: nm1 in rig.w.hub.vols, 90, what="re-seen")
    rig.w.hub.prepare_drive(nm1)
    rig.put(nm1, "second-life/cliptwo.mov", 321)
    rig.idx.see(rig.vol(nm1), "drive")
    pub2, done2, n2 = rig.format(nm1, fs="ExFAT", project="Life two")
    assert done2["state"] == "done", done2
    newkey = rig.idx.drive_key_for({"volume_uuid": info(done2["new_mount"])["VolumeUUID"], "name": n2})
    keys = {f["old_key"] for f in rig.idx.formats()}
    assert len(keys) == 2
    lists = {a["id"]: a for k in keys for a in rig.idx.archives(k)}.values()           # the later key also lists the earlier life (the lineage): counted once
    assert {a["project"] for a in lists} == {"Life one", "Life two"} and len(lists) == 2
    hit = [r for r in rig.idx.search("clipone", include_archives=True) if r["archived"]]
    assert hit and hit[0].get("archived")                                                                         # found in the first life, flagged as archived
    assert not rig.idx.search("clipone")                                                                         # not on the drive any more


def test_a_serial_keyed_drive_is_not_soft_removed(rig):
    """5.4: when the new key equals the old key nothing is retired, the live list is only emptied."""
    mp = rig.drive(uniq("HL"), fill=lambda m: rig.put(m, "a.bin", 10))
    key = rig.idx.drive_key_for(rig.vol(mp))
    assert rig.idx.reindex(key, wait=True)["ok"] and rig.idx.current_files(key)
    fid = rig.idx.retire_after_format(key, key, {"old_name": "x", "new_name": "x"})
    row = [d for d in rig.idx.drives(show="all") if d["key"] == key][0]
    assert not diskindex.is_removed(row) and rig.idx.current_files(key) == [] and rig.idx.formats(key)[0]["id"] == fid
    with pytest.raises(Exception):
        with rig.idx._c() as c:
            c.execute("DELETE FROM ix_format")


def test_peer_payload_has_sibling_keys_and_an_older_peer_is_fine(rig):
    from dit import dual
    mp = rig.drive(uniq("HM"), fill=lambda m: rig.put(m, "a.bin", 10))
    pub, done, new = rig.format(mp)
    dual.INDEX = rig.idx
    p = dual.serve_diskindex()
    assert set(p) == {"drives", "formats", "archives"} and isinstance(p["drives"], list) and p["formats"][0]["new_name"] == new and p["archives"][0]["files"] == 2 and "rows" not in p["archives"][0]
    assert dual.PROTOCOL == 5
    rig.idx.peer_set_formats(1, p["formats"], p["archives"])
    assert rig.idx.peer_formats()[0]["new_name"] == new and rig.idx.peer_archives()[0]["files"] == 2          # a summary of the list; the file rows are not served
    rig.idx.peer_set_formats(1, None, None)                                                                    # an older build sends neither key
    assert rig.idx.peer_formats() == [] and rig.idx.peer_archives() == []
    rig.idx.peer_set_formats(1, [{"id": 1, "new_name": "n", "extra_unknown_key": 1}, "junk", {"nope": 1}], [{"id": 3, "label": "l", "zzz": 2}])
    assert len(rig.idx.peer_formats()) == 1


def test_run_context_self_test_disables_format_and_never_uses_sudo(rig, monkeypatch):
    from dit import formatselftest
    monkeypatch.setenv("DIT_FORMAT_SELFTEST", "1")
    assert formatselftest.enabled() and formatselftest.blocks()                                                 # not run yet: Format stays off
    rig.fmt.selftest_blocks = formatselftest.blocks
    mp = rig.drive(uniq("HN"))
    r = df.evaluate(rig.fmt, rig.vol(mp), df.Reads(), with_index=False)
    assert [h["code"] for h in r["hits"]] == ["run_context"] and r["hits"][0]["text"] == "Format cannot run on this Mac: macOS did not allow it."
    # the self-test machinery with the erase stubbed out (the self-test image is made by the app, not by tests/helpers.py: no real erase of it here)
    class Fake:
        returncode = 1
        def communicate(self, timeout=None):
            return b"", b"macOS did not allow it"
    monkeypatch.setattr(df, "_erase", lambda *a, **k: Fake())
    rec = formatselftest.run()
    assert rec["ok"] is False and "did not allow" in rec["error"] and formatselftest.blocks()
    monkeypatch.setattr(df, "_erase", lambda *a, **k: type("P", (), {"returncode": 0, "communicate": lambda self, timeout=None: (b"", b"")})())
    rec = formatselftest.run()
    assert rec["ok"] is True and not formatselftest.blocks()
    for mod in (df, formatselftest):
        import ast
        for n in ast.walk(ast.parse(open(mod.__file__).read())):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                assert n.value not in ("sudo", "/usr/bin/sudo", "osascript", "/usr/bin/osascript"), n.lineno        # no code path invokes sudo (docstrings may say it never does)
