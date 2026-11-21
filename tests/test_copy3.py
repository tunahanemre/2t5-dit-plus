"""Copy engine, round 3 (item 4): careful reading of a card with bad sectors (per-file stall watchdog, skip once and log, settle, halt after 5 in a row),
per-volume read limits, cascading copy, and the Drive copy (role D) under the strict STUDIO-SYS-02 rules. Fake cards and drives are disk images; the 'Drive copy'
volume is a sandbox image whose name is declared the drive-copy volume for the test - the real STUDIO-SYS-02 is never touched."""
import errno, os, time
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash, sh
from dit import config, db, projects, engine
from test_scenarios import reg, fin, dest, FINAL


@pytest.fixture
def careful(w, monkeypatch):
    """Settings that make the careful mode fast, and a fault injector in front of the single source-read point."""
    db.set_setting("settle_secs", 0); db.set_setting("stall_secs", 1)
    f = type("F", (), {})()
    f.calls = {}                       # rel -> number of read attempts
    f.eio, f.hang = set(), set()
    real = engine.Offload._read_raw

    def fake(self, fd, rel):
        f.calls[rel] = f.calls.get(rel, 0) + 1
        if any(rel.endswith(x) for x in f.eio):
            raise OSError(errno.EIO, "Input/output error")
        if any(rel.endswith(x) for x in f.hang):
            time.sleep(4)
        return real(self, fd, rel)
    monkeypatch.setattr(engine.Offload, "_read_raw", fake)
    return f


def test_an_unreadable_file_is_skipped_once_and_logged_and_the_job_says_so(w, careful):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001"); reg(w, n)
    careful.eio.add("C0002.MP4")
    plug(w, n); j = fin(w)
    assert j["state"] == "attention" and j["unsafe"] == 1 and "C0002.MP4" in j["reason"] and "not retried" in j["reason"]
    assert careful.calls[[k for k in careful.calls if k.endswith("C0002.MP4")][0]] == 1             # touched ONCE: no retry round, no second attempt
    st = {(r["rel"].split("/")[-1], r["role"]): r["state"] for r in db.q("SELECT rel,role,state FROM job_file_dest WHERE job_id=?", (j["id"],))}
    assert st[("C0002.MP4", "A")] == st[("C0002.MP4", "B")] == "skipped" and st[("C0001.MP4", "A")] == st[("C0001.MP4", "B")] == "verified"
    assert dest(j["id"], "A")["state"] == "complete" and dest(j["id"], "B")["state"] == "complete"     # everything readable is copied and verified
    assert any(e["kind"] == "skipped_unreadable" for e in db.q("SELECT kind FROM event WHERE job_id=?", (j["id"],)))
    careful.eio.clear()                                                                              # the card was re-seated: an explicit Retry reads it again, once
    wait_for(lambda: j["id"] not in w.hub.running, 30, what="the finished job leaves the running table")      # the state is final a moment before the worker's cleanup (live panel, speeds) ends: Retry then refuses a running job
    w.hub.retry(j["id"])
    j = wait_for(lambda: (x := db.one("SELECT * FROM job WHERE id=?", (j["id"],))) and x["state"] == "done" and x, 90, what="done after retry")
    assert tree_hash(os.path.join(a, dest(1, "A")["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(b, dest(1, "B")["rel_dir"]), ("ascmhl",))


def test_a_stalled_read_is_given_up_after_the_watchdog_time_and_the_job_moves_on(w, careful):
    new_project(w); drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001"); reg(w, n)
    careful.hang.add("C0002.MP4")
    t0 = time.time()
    plug(w, n); j = fin(w)
    assert j["state"] == "attention" and "C0002.MP4" in j["reason"] and "stalled" in j["reason"]
    assert [r["rel"] for r in db.q("SELECT DISTINCT rel FROM job_file_dest WHERE job_id=? AND state='skipped'", (j["id"],))][0].endswith("C0002.MP4")
    assert db.one("SELECT COUNT(*) n FROM job_file_dest WHERE job_id=? AND state='verified'", (j["id"],))["n"] >= 2 * 4        # the other files, both copies


def test_five_unreadable_files_in_a_row_stop_the_run_and_leave_the_card_alone(w, careful):
    new_project(w); drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001", clips=8); reg(w, n)
    careful.eio.add("")                                                                             # every file on this card fails
    plug(w, n); j = fin(w, states=("paused", "blocked", "failed", "attention", "done", "one_copy"))
    assert j["state"] == "paused" and "5 unreadable" in j["reason"]
    assert len(careful.calls) == 5 and all(v == 1 for v in careful.calls.values()), careful.calls   # five files, each touched once; the 6th was never attempted
    assert db.one("SELECT COUNT(*) n FROM event WHERE kind='skipped_unreadable'")["n"] == 5


def test_per_volume_read_limits_throttle_the_card_and_the_read_back(w, tmp_path):
    p = tmp_path / "x.bin"; p.write_bytes(os.urandom(2_000_000))
    t0 = time.time(); engine.hash_file(str(p), "xxh64", limit=1.0); slow = time.time() - t0
    t0 = time.time(); engine.hash_file(str(p), "xxh64"); fast = time.time() - t0
    assert slow >= 1.6 and fast < 0.5, (slow, fast)
    db.set_setting("read_limits", {"CAMA_A001": 7, "DRV_A": 11})
    new_project(w); drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001"); reg(w, n)
    seen = {}
    real = engine.Offload.__init__
    def spy(self, *a, **k):
        real(self, *a, **k); seen["src"] = self.settings.get("src_read_limit"); seen["dests"] = {r: d.get("read_limit_mbs") for r, d in self.dests.items()}
    import pytest as _p
    mp = _p.MonkeyPatch(); mp.setattr(engine.Offload, "__init__", spy)
    try:
        plug(w, n); j = fin(w)
    finally:
        mp.undo()
    assert seen["src"] == 7 and seen["dests"]["A"] == 11 and seen["dests"]["B"] is None


# ---------------------------------------------------------------- Drive copy (role D) and cascading copy
def dcopy(w, monkeypatch, name="DRV_D"):
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", name)
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", config.SYSTEM_VOLUMES + (name,))
    db.set_setting("drive_copy_enabled", True)
    return drive(w, name, "D")


def test_drive_copy_is_cascaded_from_a_verified_copy_and_written_strictly(w, monkeypatch):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); d = dcopy(w, monkeypatch)
    n = card(w, "CAMA_A001"); reg(w, n)
    plug(w, n)
    j = fin(w)
    j = wait_for(lambda: (x := db.one("SELECT * FROM job WHERE id=?", (j["id"],))) and dest(x["id"], "D") and dest(x["id"], "D")["state"] == "complete" and x, 90, what="D complete")
    assert j["state"] == "done"
    drel = dest(j["id"], "D")["rel_dir"]
    assert not drel.startswith("_DIT-OFFLOADS")          # the project folder is at the volume root
    assert tree_hash(os.path.join(a, dest(1, "A")["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(d, drel), ("ascmhl", "_REPORT"))
    assert os.path.isdir(os.path.join(d, drel, "ascmhl")) and dest(j["id"], "D")["mhl_ok"] == 1          # media + MHL
    assert any(e["kind"] == "cascade" and "from" in e["text"] for e in db.q("SELECT kind,text FROM event WHERE job_id=?", (j["id"],)))       # copied from a verified copy, not the card
    # strict: only the dedicated folder and the sentinel at the volume root; no sidecar metadata, no database, no .partial left, reports once
    assert sorted(os.listdir(d)) == sorted([".2t5-dit-drive", drel.split("/")[0]] + [x for x in os.listdir(d) if x in (".fseventsd", ".Spotlight-V100", ".Trashes", ".metadata_never_index")]), os.listdir(d)
    walk = lambda: [os.path.join(r, f) for r, _, fs in os.walk(os.path.join(d, drel.split("/")[0])) for f in fs]
    wait_for(lambda: any("_REPORT" in f for f in walk()), 90, what="card report copied once to the Drive copy")          # written after the reports are built: not part of "D complete"
    found = walk()
    assert not any(f.endswith(".partial") or f.endswith(".db") or "_METADATA" in f for f in found), found
    rep = [f for f in found if "_REPORT" in f]
    assert rep and all(f.endswith((".html", ".pdf")) for f in rep)


def test_drive_copy_never_counts_as_the_second_copy_and_stays_off_while_locked(w, monkeypatch):
    new_project(w); drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); d = dcopy(w, monkeypatch)
    w.imgs.detach("DRV_B"); time.sleep(1.5)
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w)
    assert j["state"] == "one_copy" and j["unsafe"] == 1                                              # A + D is still ONE safe copy pair short: D is not copy B
    wait_for(lambda: dest(j["id"], "D") and dest(j["id"], "D")["state"] == "complete", 90, what="D done anyway")
    db.set_setting("drive_copy_enabled", False)                                                       # locked again: nothing more is written there
    n2 = card(w, "CAMA_A002", seed=2); reg(w, n2, "A02"); plug(w, n2)
    j2 = fin(w, n=2)
    assert dest(j2["id"], "D") is None
