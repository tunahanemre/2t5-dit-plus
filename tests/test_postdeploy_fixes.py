"""2026-11-09 post-deploy hotfix (branch fix/postdeploy):
 A. system volumes never prompt (no pending row, no new_drive alert, no modal count, no macOS notification), with or without drive_choice rows; the start cleanup resolves old alerts;
 B. the Drive-copy volume (STUDIO-SYS-02) is never offered as a backup drive while its lock is on (target_allowed False + reason on every target path);
 C. jobs and proxy/dailies jobs of a soft-deleted project leave the Offload page, the day counter, alerts and the queue (display filter: no row is touched);
 D. US spelling in user-facing text.
No disk image: plain directories and faked probe facts (the helpers of test_drive_ask_once)."""
import json, os, re
import pytest
from dit import api, audit, chain, choice, config, dailies, db, gaps, guard, notify, visible, volumes
from test_drive_ask_once import ask, _vol, FACTS, REMOUNTS     # noqa: F401  (fixture + helpers)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYSTEM_NAMES = ("STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-ARCHIVE-A", "ARCH05")            # the five the live mini asked about on 2026-11-09


def _attach_all(w, names, **kw):
    ms = []
    for n in names:
        m = _vol(w, n, uuid="U-" + n, **kw)
        w.hub.ignore.pop(m, None)
        w.hub._attach(m)
        ms.append(m)
    return ms


def _new_drive_alerts():
    return db.q("SELECT * FROM alert WHERE kind='new_drive'")


# ======================================================================================================================================
# A. system volumes never prompt
# ======================================================================================================================================
def test_five_system_drives_plugged_ask_nothing(ask):
    w = ask
    ms = _attach_all(w, SYSTEM_NAMES, dirs=["Projects"])
    for m in ms:
        assert w.hub.vols[m]["kind"] == "system", (m, w.hub.vols[m])
    assert w.hub.pending_drives() == []
    st = api.state(w.hub)
    assert st["drives_pending"] == 0 and st["pending_drives"] == []
    assert _new_drive_alerts() == [] and not [a for a in st["alerts"] if a["kind"] in ("new_drive", "unclassified")]
    assert w.notes == [] and not REMOUNTS                                  # no macOS notification, nothing remounted
    assert db.q("SELECT * FROM drive_choice") == [] and db.q("SELECT * FROM drive") == []
    assert not [c for c in st["cards"] if c["type"] in ("unclassified", "drive", "card")]
    assert sorted(st["system_ignored"]) == sorted(["Drive copy (off)" if n == "STUDIO-SYS-02" else n for n in SYSTEM_NAMES])           # the one quiet line in Setup -> Drives
    for m in ms:
        assert os.listdir(m) == ["Projects"]                               # never touched


def test_excluded_and_suffixed_names_are_silent_too(ask):
    w = ask
    ms = _attach_all(w, ("A001", "STUDIO-SYS-04 1", "studio-sys-03", "４ＴＥ05"))
    assert all(w.hub.vols[m]["kind"] == "system" for m in ms)
    assert w.hub.pending_drives() == [] and _new_drive_alerts() == []


def test_an_ordinary_new_drive_still_asks_once(ask):
    w = ask
    m, = _attach_all(w, ("BACKUP-NEW",), dirs=["Projects"])
    assert w.hub.vols[m]["kind"] == "needs_choice"
    assert [p["name"] for p in w.hub.pending_drives()] == ["BACKUP-NEW"] and len(_new_drive_alerts()) == 1


def test_classification_does_not_depend_on_drive_choice_rows(ask):
    """The stopgap on the live mini wrote role=ignore / source=user rows. With them, without them, with a 'target' row: the same answer, and the rows are never deleted."""
    w = ask
    for role in (None, "ignore", "target", "card"):
        db.run("DELETE FROM drive_choice")
        if role:
            for n in SYSTEM_NAMES:
                choice.remember({"name": n, "volume_uuid": "U-" + n, "capacity": 10**12}, role, "user")
        n_rows = len(db.q("SELECT * FROM drive_choice"))
        for m in _attach_all(w, SYSTEM_NAMES):
            assert w.hub.vols[m]["kind"] in ("system", "ignored"), (role, w.hub.vols[m]["kind"])
        assert w.hub.pending_drives() == [] and _new_drive_alerts() == []
        assert len(db.q("SELECT * FROM drive_choice")) == n_rows           # nothing deleted
        assert not any(v.get("kind") in ("card", "drive") for v in w.hub.vols.values())

def _seed_alerts():
    db.run("DELETE FROM alert"); db.run("DELETE FROM drive_choice"); db.run("DELETE FROM setting WHERE key='newdrive_system_cleanup_1'")
    ids = {}
    for n in SYSTEM_NAMES + ("BACKUP-NEW",):
        ids[n] = notify.alert("new_drive", "New drive: %s. Choose what it is." % n, card_key=n, level="info", dedupe="newdrive:" + n, telegram=False)
    return ids


def test_startup_cleanup_resolves_old_new_drive_alerts_restorably_and_keeps_user_rows(w, monkeypatch):
    ids = _seed_alerts()
    other = notify.alert("low_space", "low", card_key="STUDIO-SYS-04", level="warn", dedupe="x1")      # not a new_drive alert: untouched
    for n in SYSTEM_NAMES:
        choice.remember({"name": n, "volume_uuid": "U-" + n, "capacity": 10**12}, "ignore", "user")
    rows_before = db.q("SELECT * FROM drive_choice ORDER BY drive_key")
    n = choice.cleanup_system_prompts_once()
    assert n == len(SYSTEM_NAMES)
    active = {r["card_key"] for r in db.q("SELECT card_key FROM alert WHERE active=1 AND kind='new_drive'")}
    assert active == {"BACKUP-NEW"}
    assert db.one("SELECT active FROM alert WHERE id=?", (other,))["active"] == 1
    assert db.q("SELECT * FROM drive_choice ORDER BY drive_key") == rows_before         # user answers are never removed
    logged = {a["drive"]: a for a in audit.tail(300) if a.get("a") == "newdrive_system_cleanup"}
    assert set(logged) == set(SYSTEM_NAMES)
    for nm, a in logged.items():
        assert a["row"]["id"] == ids[nm] and a["row"]["active"] == 1 and a["row"]["text"]          # the whole row: restore = UPDATE alert SET active=1 WHERE id=...
    assert choice.cleanup_system_prompts_once() == 0 and db.get_setting("newdrive_system_cleanup_1")     # once per Mac
    assert "matching is by NAME ONLY" in choice.cleanup_system_prompts_once.__doc__.replace("\n", " ") or "NAME ONLY" in choice.cleanup_system_prompts_once.__doc__


def test_startup_cleanup_resolves_only_rows_this_mac_authored(w, monkeypatch):
    """A node: alert ids carry the author's slot (id >> 40). The other Mac's rows are left alone (its next ship would re-activate them); they are hidden at display time instead."""
    from dit import node
    ids = _seed_alerts()
    monkeypatch.setattr(node, "slot", lambda: 1)                                         # this Mac is slot 1: the seeded rows (small ids) were authored by slot 0, the peer
    assert choice.cleanup_system_prompts_once() == 0
    assert {r["card_key"] for r in db.q("SELECT card_key FROM alert WHERE active=1 AND kind='new_drive'")} == set(ids)
    assert db.get_setting("newdrive_system_cleanup_1")                                   # lists are complete: stamped even though nothing was ours
    db.run("DELETE FROM setting WHERE key='newdrive_system_cleanup_1'")
    monkeypatch.setattr(node, "slot", lambda: 0)                                         # slot 0 owns them
    assert choice.cleanup_system_prompts_once() == len(SYSTEM_NAMES)
    # ... and the display hides the peer's re-activated rows whatever the cleanup did
    db.run("UPDATE alert SET active=1 WHERE kind='new_drive'")
    assert {a["card_key"] for a in api.hide_silent_new_drive(db.q("SELECT * FROM alert WHERE active=1"))} == {"BACKUP-NEW"}


def test_startup_cleanup_stamps_only_when_system_and_excluded_lists_are_both_set(w, monkeypatch):
    _seed_alerts()
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ())                                  # a half-set env file
    assert choice.cleanup_system_prompts_once() == 0
    assert db.one("SELECT COUNT(*) n FROM alert WHERE active=1 AND kind='new_drive'")["n"] == len(SYSTEM_NAMES) + 1 and not db.get_setting("newdrive_system_cleanup_1")
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ("STUDIO-SYS-01",)); monkeypatch.setattr(config, "SYSTEM_VOLUMES", ())
    assert choice.cleanup_system_prompts_once() == 0 and not db.get_setting("newdrive_system_cleanup_1")
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", ("STUDIO-SYS-04",))                         # both set: runs, and a name only on the system list is judged
    assert choice.cleanup_system_prompts_once() == 2 and db.get_setting("newdrive_system_cleanup_1")      # STUDIO-SYS-04 (system list) + STUDIO-SYS-02 (the Drive-copy volume)


def test_startup_cleanup_audits_only_rows_that_changed(w, monkeypatch):
    ids = _seed_alerts()
    real_run = db.run
    def run(sql, args=()):                                                               # the UPDATE of one row does not take (another writer got there first)
        if sql.startswith("UPDATE alert SET active=0 WHERE id=?") and args[0] == ids["STUDIO-SYS-03"]:
            return None
        return real_run(sql, args)
    monkeypatch.setattr(db, "run", run)
    n = choice.cleanup_system_prompts_once()
    monkeypatch.setattr(db, "run", real_run)
    logged = {a["drive"] for a in audit.tail(300) if a.get("a") == "newdrive_system_cleanup"}
    assert n == len(SYSTEM_NAMES) - 1 and "STUDIO-SYS-03" not in logged and len(logged) == n


def test_hub_start_survives_a_raising_cleanup_step(w, monkeypatch):
    """The real Hub.start wiring: a cleanup step that raises must not keep the server down, and its once-flag stays unset so the next start tries again."""
    db.run("DELETE FROM setting WHERE key='newdrive_system_cleanup_1'")          # the fixture hub already ran the real step
    def boom():
        raise RuntimeError("locked")
    monkeypatch.setattr(choice, "cleanup_system_prompts_once", boom)
    h = chain.Hub(volumes_dir=w.root)
    h.start()
    try:
        assert h.watcher is not None and h.house.is_alive()                              # it started
        assert not db.get_setting("newdrive_system_cleanup_1")
    finally:
        h.stop(); h.watcher.join(6); h.house.join(1)
    ran = []
    monkeypatch.setattr(choice, "cleanup_system_prompts_once", lambda: ran.append(1))
    h2 = chain.Hub(volumes_dir=w.root); h2.start()
    try:
        assert ran == [1]                                                                # and the step IS part of the start (the old test only asked whether a tuple contained itself)
    finally:
        h2.stop(); h2.watcher.join(6); h2.house.join(1)


def test_silenced_volume_writes_one_audit_line_and_no_probe_of_its_own(ask):
    w = ask
    ms = _attach_all(w, ("STUDIO-SYS-04",), dirs=["Projects"])
    _attach_all(w, ("STUDIO-SYS-04",), dirs=["Projects"])                                    # a second attach event of the same mount
    lines = [a for a in audit.tail(300) if a.get("a") == "silent_system" and a.get("volume") == "STUDIO-SYS-04"]
    assert len(lines) == 1 and lines[0]["why"] == "system_list" and lines[0]["mount"] == ms[0]
    assert os.listdir(ms[0]) == ["Projects"] and not REMOUNTS


def test_a_pending_row_for_a_volume_the_list_learns_later_is_not_listed(ask, monkeypatch):
    w = ask
    m, = _attach_all(w, ("LATE-ONE",))
    assert [p["name"] for p in w.hub.pending_drives()] == ["LATE-ONE"]
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", config.SYSTEM_VOLUMES + ("LATE-ONE",))
    assert w.hub.pending_drives() == []


def test_mutation_without_the_system_guard_the_prompt_comes_back(ask, monkeypatch):
    """Mutation check: switch the guard OFF (names never match) and the very scenario of the first test must show pending rows and alerts. If this ever stays empty, the guard
    tests above would be passing for the wrong reason."""
    w = ask
    monkeypatch.setattr(guard, "system_volume_name", lambda *a: False)
    monkeypatch.setattr(guard, "silent_system", lambda *a, **k: False)
    monkeypatch.setattr(guard, "is_drive_copy", lambda n: False)
    monkeypatch.setattr(guard, "excluded_name", lambda *a: False)
    _attach_all(w, SYSTEM_NAMES, dirs=["Projects"])
    assert len(w.hub.pending_drives()) >= 3 and len(_new_drive_alerts()) >= 3            # the regression this hotfix removes


def test_mutation_only_the_gate_skip_removed_still_fails_a_guard_test(ask, monkeypatch):
    """Second mutation: classify says 'unclassified' (the old behaviour) while is_silent_system is forced False -> prompts again."""
    w = ask
    monkeypatch.setattr(chain.Hub, "is_silent_system", staticmethod(lambda v: False))
    monkeypatch.setattr(volumes, "classify", lambda v: ("unclassified", "unknown drive"))
    _attach_all(w, SYSTEM_NAMES)
    assert len(w.hub.pending_drives()) == len(SYSTEM_NAMES)


# ======================================================================================================================================
# B. STUDIO-SYS-02 (the Drive-copy volume) is never offered as a backup drive while locked
# ======================================================================================================================================
def test_drive_copy_volume_is_not_a_target_while_locked_on_every_path(ask):
    w = ask
    db.set_setting("drive_copy_enabled", False)
    m = _vol(w, "STUDIO-SYS-02", uuid="U-STUDIO_SYS_02")
    w.hub.ignore.pop(m, None); w.hub._attach(m)
    v = w.hub.vols[m]
    assert v["kind"] == "system"
    why = choice.target_blocked({**v, "mount": m})
    assert why and "Drive copy (STUDIO-SYS-02) is off" in why
    # state row (otherCard) and the remembered list carry target_allowed False + the reason
    w.hub.vols[m] = {**v, "kind": "unclassified"}                              # as the page would draw it if it were listed
    row = [c for c in api.state(w.hub)["cards"] if c["type"] == "unclassified" and c["name"] == "STUDIO-SYS-02"][0]
    assert row["target_allowed"] is False and row["target_blocked_why"] == why
    w.hub.vols[m] = v
    choice.remember({"name": "STUDIO-SYS-02", "volume_uuid": "U-STUDIO_SYS_02", "capacity": 10**12}, "ignore", "user")
    assert not [r for r in choice.remembered(w.hub) if r["name"] == "STUDIO-SYS-02"]      # UI round 2: the Drive copy is never listed in the remembered list (hidden server-side), so it cannot be picked there at all
    rem = {"drive_key": db.one("SELECT drive_key FROM drive_choice WHERE role=?", ("ignore",))["drive_key"]}
    pend = choice.pending_item({**v, "mount": m, "drive_key": "kx"})
    assert pend["target_allowed"] is False and pend["target_blocked_why"]
    # every action path refuses and writes nothing
    key = rem["drive_key"]
    with pytest.raises(ValueError, match="is off"):
        w.hub._rechoose(key, "target")                                          # Setup -> Drives, "Use as backup drive"
    with pytest.raises(ValueError, match="is off"):
        w.hub.prepare_drive(m)                                                  # POST /api/drive/prepare, choose_drive(target)
    with pytest.raises(guard.GuardError, match="is off"):
        volumes.prepare_drive(m, "TOKEN")                                       # the low-level writer
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL)) and os.listdir(m) == []
    assert db.one("SELECT role FROM drive_choice WHERE drive_key=?", (key,))["role"] == "ignore"
    assert not REMOUNTS


def test_drive_copy_role_d_unchanged_once_switched_on(ask):
    """Role D as before: switched on -> target_allowed True, Prepare writes the sentinel, the volume is a drive again."""
    w = ask
    db.set_setting("drive_copy_enabled", True)
    m = _vol(w, "STUDIO-SYS-02", uuid="U-STUDIO_SYS_02")
    w.hub.ignore.pop(m, None); w.hub._attach(m)
    assert w.hub.vols[m]["kind"] == "unclassified"                             # reachable for Prepare ...
    assert w.hub.pending_drives() == [] and _new_drive_alerts() == []          # ... but never asked about
    assert choice.target_blocked({**w.hub.vols[m], "mount": m}) is None
    choice.remember({"name": "STUDIO-SYS-02", "volume_uuid": "U-STUDIO_SYS_02", "capacity": 10**12}, "ignore", "user")       # the stopgap row
    w.hub.prepare_drive(m)
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    assert db.one("SELECT role FROM drive_choice WHERE volume_uuid='U-STUDIO_SYS_02'")["role"] == "target"          # prepare flips the stopgap row to target
    assert w.hub.vols[m]["kind"] == "drive" and w.hub.pending_drives() == [] and _new_drive_alerts() == []

# ======================================================================================================================================
# C. SETTLED jobs of a soft-deleted project leave the Offload page (display filter); nothing unsettled is ever hidden
# ======================================================================================================================================
DELETED_AT = "2026-11-08T10:00:00.000Z"


def _stamps():
    cols = {r["name"] for r in db.q("PRAGMA table_info(project)")}
    for c in ("deleted_at", "restored_at"):
        if c not in cols:
            db.run("ALTER TABLE project ADD COLUMN %s TEXT" % c)
    visible.reset()


def _project(name, deleted=False):
    pid = db.run("INSERT INTO project(name,created) VALUES(?,?)", (name, db.now()))
    if deleted:
        db.run("UPDATE project SET deleted_at=? WHERE id=?", (DELETED_AT, pid))
    return pid


def _job(pid, label, state="done", dests=("A", "B"), files="verified", **kw):
    """A job with copies A/B complete and its files verified: SETTLED unless a kwarg says otherwise."""
    n = (db.one("SELECT COALESCE(MAX(n),0)+1 n FROM shoot_day WHERE project_id=?", (pid,)) or {"n": 1})["n"] if pid < 9000 else 1
    day = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, n, "2026-11-09")) if pid < 9000 else 1
    j = db.run("INSERT INTO job(project_id,day_id,state,card_label,source_name,created,total_files,total_bytes) VALUES(?,?,?,?,?,?,?,?)", (pid, day, state, label, label, db.now(), 3, 1000))
    for r in dests:
        db.run("INSERT INTO job_dest(job_id,role,state) VALUES(?,?,?)", (j, r, kw.get("dest_state", "complete")))
    if files:
        db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,?)", (j, "a.mov", 10))
        for r in dests:
            db.run("INSERT INTO job_file_dest(job_id,rel,role,state) VALUES(?,?,?,?)", (j, "a.mov", r, files))
    return j


def _pjob(name, job_ids, kind="dailies", state="done"):
    p = db.run("INSERT INTO pjob(name,kind,preset_json,state,created) VALUES(?,?,?,?,?)", (name, kind, "{}", state, db.now()))
    for j in job_ids:
        db.run("INSERT INTO pjob_clip(pjob,job_id,rel,state) VALUES(?,?,?,?)", (p, j, "A001C001.mov", "done"))
    return p


def _ids(rows, key="job_id"):
    return {r.get(key) for r in rows}


def test_settled_jobs_of_deleted_projects_leave_the_page_counter_alerts_and_queue(w):
    _stamps()
    live, dead = _project("2026-11-LIVE-X"), _project("2026-11-ZZZ-DEAD", deleted=True)
    j_live, j_dead1, j_dead2, j_none = _job(live, "LIVE-1"), _job(dead, "DEAD-1"), _job(dead, "DEAD-2"), _job(9999, "NOPROJECT-1")       # 9999: no project row at all
    p_dead, p_live, p_none, p_empty = _pjob("ZZZ proxy", [j_dead1, j_dead2]), _pjob("live proxy", [j_live]), _pjob("orphan proxy", [j_none]), _pjob("no clips", [])
    a_dead_info = notify.alert("safe", "dead info", card_key="D", level="ok", dedupe="a1", job_id=j_dead1, telegram=False)
    a_live = notify.alert("card_removed", "live", card_key="L", level="warn", dedupe="a3", job_id=j_live, telegram=False)
    a_none = notify.alert("info", "no project", card_key="N", level="info", dedupe="a4", job_id=j_none, telegram=False)
    counts = {t: db.one("SELECT COUNT(*) n FROM %s" % t)["n"] for t in ("job", "pjob", "pjob_clip", "alert", "project")}
    st = api.state(w.hub)
    rj = _ids(st["recent_jobs"])
    assert {j_live, j_none} <= rj and not {j_dead1, j_dead2} & rj
    assert all(r["project_deleted"] is False for r in st["recent_jobs"])                       # visible rows of live projects carry the tag, False
    assert {a["id"] for a in st["alerts"]} == {a_live, a_none}
    assert st["hidden_offloads"] == {"count": 2}
    q = dailies.queue_view()["jobs"]
    assert {j["id"] for j in q} == {p_live, p_none, p_empty} and p_dead not in {j["id"] for j in q}
    assert {t: db.one("SELECT COUNT(*) n FROM %s" % t)["n"] for t in counts} == counts            # a display filter only: not one row deleted
    # the list of what is hidden: read-only, same shape as recent_jobs rows + project_name + deleted_at, no 30-row limit
    h = api.hidden_offloads(w.hub)["jobs"]
    assert _ids(h) == {j_dead1, j_dead2} and all(r["project_name"] == "2026-11-ZZZ-DEAD" and r["deleted_at"] == DELETED_AT and r["project_deleted"] is True for r in h)
    assert set(h[0]) >= set(st["recent_jobs"][0])
    # restoring brings every job back
    db.run("UPDATE project SET restored_at=? WHERE id=?", ("2026-11-09T09:00:00.000Z", dead))
    st = api.state(w.hub)
    assert {j_dead1, j_dead2} <= _ids(st["recent_jobs"]) and st["hidden_offloads"] == {"count": 0}
    assert p_dead in {j["id"] for j in dailies.queue_view()["jobs"]}


def test_hidden_offloads_is_always_present_and_zero_on_a_plain_database(w, monkeypatch):
    monkeypatch.setattr(visible, "has_stamps", lambda: False)                              # always runs: no dependence on the test database's columns
    pid = _project("2026-11-PLAIN")
    j = _job(pid, "P1")
    st = api.state(w.hub)
    assert st["hidden_offloads"] == {"count": 0} and api.deleted_projects() == []
    assert j in _ids(st["recent_jobs"]) and st["recent_jobs"][0]["project_deleted"] is False
    assert api.hidden_offloads(w.hub) == {"jobs": []}
    assert visible.live_job_sql("j") == "1=1" and visible.hidden_pjob_sql("pjob") == "0" and visible.project_settled(pid) is False


@pytest.mark.parametrize("state", ["running", "waiting", "paused", "blocked", "queued", "attention", "one_copy", "failed", "mhl_error"])
def test_an_unsettled_job_of_a_deleted_project_is_never_hidden(w, state):
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-U", deleted=True)
    j = _job(dead, "UNSETTLED", state=state)
    st = api.state(w.hub)
    row = [r for r in st["recent_jobs"] if r["job_id"] == j]
    assert row and row[0]["project_deleted"] is True and st["hidden_offloads"] == {"count": 0}
    assert api.hidden_offloads(w.hub) == {"jobs": []}


def test_a_done_job_that_is_not_fully_copied_or_verified_is_not_settled(w):
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-V", deleted=True)
    j_copy = _job(dead, "NOCOPY", dest_state="missing")                                    # copy A/B not complete
    j_ver = _job(dead, "NOVERIFY", files="pending")                                        # a file not verified
    j_ok = _job(dead, "SETTLED")
    j_skip = _job(dead, "SKIPPED", files="skipped")                                        # skipped counts as verified
    shown = _ids(api.state(w.hub)["recent_jobs"])
    assert {j_copy, j_ver} <= shown and not {j_ok, j_skip} & shown


def test_a_bad_alert_on_an_unsettled_job_of_a_deleted_project_reaches_page_door_and_telegram(w):
    from dit import door
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-T", deleted=True)
    j = _job(dead, "FAILED-ONE", state="failed")
    j_settled = _job(dead, "FINE-ONE")
    bad = notify.alert("verify_failed", "verify failed", card_key="F", level="bad", dedupe="b1", job_id=j)          # telegram queued
    bad_settled_job = notify.alert("verify_failed", "bad on a done job", card_key="G", level="bad", dedupe="b2", job_id=j_settled, telegram=False)
    st = api.state(w.hub)
    row = [a for a in st["alerts"] if a["id"] == bad]
    assert row and row[0]["project_deleted"] is True                                       # the page: shown, tagged
    assert bad_settled_job in {a["id"] for a in st["alerts"]}                              # an active bad alert of its own makes even a done job unsettled: it stays
    assert j_settled in _ids(st["recent_jobs"])
    assert bad in {a["id"] for a in door.read(w.hub, "alerts", {})["alerts"]}              # the door: unfiltered
    assert db.one("SELECT tg_state FROM alert WHERE id=?", (bad,))["tg_state"] in ("pending", "sent")      # Telegram: never filtered (it is the safety channel)
    jobs = door.read(w.hub, "jobs", {})["jobs"]
    assert {r["job_id"]: r["project_deleted"] for r in jobs}[j] is True and door.read(w.hub, "job", {"id": j})["project_deleted"] is True


def test_gap_alerts_and_sweep_work_at_project_level(w):
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-Z", deleted=True)
    j = _job(dead, "DEAD-Z")
    db.run("UPDATE job SET finished=? WHERE id=?", (db.now(), j))
    g = notify.alert("gaps_open", "gap", card_key="Cam A", level="info", dedupe="gaps:%s:x" % dead, project_id=dead, telegram=False)
    assert visible.project_settled(dead) is True
    assert g in {a["id"] for a in api.state(w.hub)["alerts"]}                              # an existing gap alert stays visible ...
    assert [a for a in api.state(w.hub)["alerts"] if a["id"] == g][0]["project_deleted"] is True          # ... and tagged
    calls = []
    orig = gaps.compute
    gaps.compute = lambda pid, *a, **k: calls.append(pid) or orig(pid, *a, **k)
    try:
        gaps.raise_alerts()
        assert calls == []                                                                 # deleted AND all settled: no gap computation, no new alert
        _job(dead, "RUNNING-Z", state="running")                                           # one unsettled job: the project is not settled any more
        db.run("UPDATE job SET finished=? WHERE project_id=?", (db.now(), dead))
        assert visible.project_settled(dead) is False
        gaps.raise_alerts()
        assert calls == [dead]
    finally:
        gaps.compute = orig
    # the finished-job sweep: a settled deleted project is skipped, restoring it checks it again
    db.run("UPDATE job SET state='done' WHERE project_id=?", (dead,))
    db.run("DELETE FROM job_dest WHERE job_id IN (SELECT id FROM job WHERE project_id=?)", (dead,))
    db.run("INSERT INTO job_dest(job_id,role,state) VALUES(?,?,?)", (j, "A", "complete"))
    db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,?)", (j, "missing.mov", 10))
    for x in db.q("SELECT id FROM job WHERE project_id=? AND id!=?", (dead, j)):
        db.run("UPDATE job SET state='done' WHERE id=?", (x["id"],))
        db.run("INSERT OR IGNORE INTO job_dest(job_id,role,state) VALUES(?,?,?)", (x["id"], "A", "complete"))
    assert visible.project_settled(dead) is True and j not in w.hub.sweep_done_jobs()
    db.run("UPDATE project SET restored_at=? WHERE id=?", ("2026-11-09T09:00:00.000Z", dead))
    assert j in w.hub.sweep_done_jobs()


def test_deleted_projects_list_counts_hidden_and_unfinished(w):
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-L", deleted=True)
    _job(dead, "A"); _job(dead, "B"); _job(dead, "RUN", state="running")
    p = [x for x in api.deleted_projects() if x["id"] == dead][0]
    assert p["hidden_offloads"] == 2 and p["unfinished_visible"] == 1 and p["deleted_at"] == DELETED_AT


def test_clearance_list_hides_settled_and_tags_unsettled(w):
    from dit import clearance
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-C", deleted=True)
    j_ok, j_run = _job(dead, "C-OK"), _job(dead, "C-RUN", state="failed")
    for j in (j_ok, j_run):
        db.run("INSERT INTO card_clearance(kind,job_id,who_json,ts,ts_utc) VALUES('sign',?,?,?,?)", (j, "[]", db.now(), db.now()))
    out = {r["job_id"]: r for r in clearance.list_()}
    assert j_ok not in out and out[j_run]["project_deleted"] is True
    assert j_ok in {r["job_id"] for r in clearance.list_(job=j_ok)}                         # a job asked for by id still answers


def test_has_stamps_keeps_the_last_known_answer_when_a_check_fails_and_logs_once(w, monkeypatch, caplog):
    import logging
    _stamps(); visible.reset()
    assert visible.has_stamps() is True
    real = db.q
    def broken(sql, args=()):
        if sql.startswith("PRAGMA table_info(project)"):
            raise RuntimeError("database is locked")
        return real(sql, args)
    monkeypatch.setattr(db, "q", broken)
    with caplog.at_level(logging.WARNING, logger="dit.visible"):
        assert visible.has_stamps() is True and visible.has_stamps() is True               # a transient error does not flash the hidden rows back
    assert len([r for r in caplog.records if "could not read the project columns" in r.getMessage()]) == 1       # one log line, not one per poll
    monkeypatch.setattr(db, "q", real)
    visible.reset()
    monkeypatch.setattr(db, "q", broken)
    assert visible.has_stamps() is False                                                    # never answered before: False
    monkeypatch.setattr(db, "q", real)
    assert visible.has_stamps() is True                                                     # a good check answers again at once: True is never cached for good


def test_has_stamps_follows_a_rebuilt_plain_database(w):
    _stamps(); visible.reset()
    assert visible.has_stamps() is True
    db.run("ALTER TABLE project RENAME TO project_old")
    db.run("CREATE TABLE project(id INTEGER PRIMARY KEY, name TEXT, created TEXT)")          # repl.py rebuilt a plain table
    try:
        assert visible.has_stamps() is False
    finally:
        db.run("DROP TABLE project"); db.run("ALTER TABLE project_old RENAME TO project")


def test_mutation_without_the_settled_rule_an_unsettled_job_would_be_hidden(w, monkeypatch):
    """If the 'settled' predicate is made always true (the old behaviour: hide everything of a deleted project) the unsettled-job guarantee must break."""
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-M", deleted=True)
    j = _job(dead, "RUNNING-M", state="running")
    monkeypatch.setattr(visible, "settled_job_sql", lambda j="j": "1=1")
    assert j not in _ids(api.state(w.hub)["recent_jobs"])                                   # the regression the reviews found


# ======================================================================================================================================
# D. US spelling in user-facing text
# ======================================================================================================================================
def _strings_of(path):
    out = []
    in_block = False
    for i, ln in enumerate(open(path, encoding="utf-8"), 1):
        s = ln
        if in_block:                                              # a /* ... */ comment spanning lines
            if "*/" not in s:
                continue
            s = s.split("*/", 1)[1]; in_block = False
        s = re.sub(r"/\*.*?\*/", "", s)
        if "/*" in s:
            s = s.split("/*", 1)[0]; in_block = True
        s = re.sub(r"(^|\s)//.*$", "", s)
        if re.search(r"\b(?:[Cc]entre|[Gg]rey)\w*", s):
            out.append((i, s.strip()[:140]))
    return out


def test_user_facing_text_uses_us_spelling():
    ui = os.path.join(ROOT, "ui")
    bad = []
    for fn in sorted(os.listdir(ui)):
        if fn.endswith((".js", ".html")):
            for i, s in _strings_of(os.path.join(ui, fn)):
                if "LABELS = [" in s or "'Grey'" in s or "--grey" in s or "var(--grey" in s:        # slate.js: the STORED label value 'Grey' (display maps to Gray)
                    continue
                bad.append((fn, i, s))
    assert bad == [], bad
    assert "Center cross" in open(os.path.join(ui, "player.js")).read() and "Centre cross" not in open(os.path.join(ui, "player.js")).read()
    assert "Top center" in open(os.path.join(ui, "proxies.js")).read() and "Bottom center" in open(os.path.join(ui, "proxies.js")).read()


def test_slate_label_value_stays_grey_in_the_data_and_shows_gray():
    from dit import slate
    assert "Grey" in slate.LABELS and "Gray" not in slate.LABELS               # the stored value (and the other Mac's rows) never change
    js = open(os.path.join(ROOT, "ui", "slate.js")).read()
    assert "SHOWN = (x) => (x === 'Grey' ? 'Gray' : x)" in js and "value=\"${x}\"" in js


def test_a_cancelled_job_with_no_file_copied_is_settled_even_with_missing_copies(w):
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-K", deleted=True)
    j_none = _job(dead, "CANCEL-NONE", state="cancelled", dest_state="missing", files=None)            # cancelled, copies missing, no file row at all
    j_pending = _job(dead, "CANCEL-PENDING", state="cancelled", dest_state="missing", files="pending")    # file rows only pending: nothing was copied
    j_copied = _job(dead, "CANCEL-COPIED", state="cancelled", dest_state="missing", files="verified")      # a file WAS copied and verified: stays
    j_bad = _job(dead, "CANCEL-BADFILE", state="cancelled", dest_state="missing", files="failed")          # a bad file row: stays
    j_alert = _job(dead, "CANCEL-ALERT", state="cancelled", dest_state="missing", files=None)
    notify.alert("verify_failed", "bad", card_key="K", level="bad", dedupe="k1", job_id=j_alert, telegram=False)      # an active bad alert of its own: stays
    j_fail = _job(dead, "FAILED-ONE", state="failed", dest_state="missing", files=None)                      # an offload job that failed: stays, as before
    shown = _ids(api.state(w.hub)["recent_jobs"])
    assert not {j_none, j_pending} & shown
    assert {j_copied, j_bad, j_alert, j_fail} <= shown


def test_a_proxy_job_of_a_deleted_project_is_settled_when_done_cancelled_or_failed(w):
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-P", deleted=True)
    j = _job(dead, "P1")
    gone = {s: _pjob("px-" + s, [j], state=s) for s in ("done", "cancelled", "failed")}
    kept = {s: _pjob("px-" + s, [j], state=s) for s in ("queued", "running", "paused", "stopped")}
    shown = {x["id"] for x in dailies.queue_view(kinds=("dailies",))["jobs"]}
    assert not set(gone.values()) & shown or set(gone.values()) == {gone["cancelled"]} & set(gone.values())      # cancelled is never listed by the queue anyway
    assert gone["done"] not in shown and gone["failed"] not in shown
    assert set(kept.values()) <= shown and all(x["project_deleted"] for x in dailies.queue_view()["jobs"] if x["id"] in kept.values())
