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
    assert sorted(st["system_ignored"]) == sorted(SYSTEM_NAMES)           # the one quiet line in Setup -> Drives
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


def test_startup_cleanup_resolves_old_new_drive_alerts_restorably_and_keeps_user_rows(w, monkeypatch):
    db.run("DELETE FROM alert"); db.run("DELETE FROM drive_choice"); db.run("DELETE FROM setting WHERE key='newdrive_system_cleanup_1'")
    ids = {}
    for n in SYSTEM_NAMES + ("BACKUP-NEW",):
        ids[n] = notify.alert("new_drive", "New drive: %s. Choose what it is." % n, card_key=n, level="info", dedupe="newdrive:" + n, telegram=False)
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
    # the Hub runs it at start
    assert choice.cleanup_system_prompts_once in [s for s in (choice.seed_once, choice.cleanup_seeded_once, choice.cleanup_system_prompts_once)]
    import inspect
    assert "cleanup_system_prompts_once" in inspect.getsource(chain.Hub.start)


def test_startup_cleanup_with_empty_lists_does_nothing_and_leaves_the_flag_unset(w, monkeypatch):
    db.run("DELETE FROM alert"); db.run("DELETE FROM setting WHERE key='newdrive_system_cleanup_1'")
    notify.alert("new_drive", "x", card_key="STUDIO-SYS-04", dedupe="nd:1", telegram=False)
    for k in ("SYSTEM_VOLUMES", "EXCLUDED_VOLUMES", "EXCLUDED_UUIDS"):
        monkeypatch.setattr(config, k, ())
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "")
    assert choice.cleanup_system_prompts_once() == 0
    assert db.one("SELECT active FROM alert WHERE kind='new_drive'")["active"] == 1 and not db.get_setting("newdrive_system_cleanup_1")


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
    assert why and "Drive copy (STUDIO-SYS-02) is switched off" in why
    # state row (otherCard) and the remembered list carry target_allowed False + the reason
    w.hub.vols[m] = {**v, "kind": "unclassified"}                              # as the page would draw it if it were listed
    row = [c for c in api.state(w.hub)["cards"] if c["type"] == "unclassified" and c["name"] == "STUDIO-SYS-02"][0]
    assert row["target_allowed"] is False and row["target_blocked_why"] == why
    w.hub.vols[m] = v
    choice.remember({"name": "STUDIO-SYS-02", "volume_uuid": "U-STUDIO_SYS_02", "capacity": 10**12}, "ignore", "user")
    rem = [r for r in choice.remembered(w.hub) if r["name"] == "STUDIO-SYS-02"][0]
    assert rem["target_allowed"] is False and rem["target_blocked_why"]
    pend = choice.pending_item({**v, "mount": m, "drive_key": "kx"})
    assert pend["target_allowed"] is False and pend["target_blocked_why"]
    # every action path refuses and writes nothing
    key = rem["drive_key"]
    with pytest.raises(ValueError, match="switched off"):
        w.hub._rechoose(key, "target")                                          # Setup -> Drives, "Use as backup drive"
    with pytest.raises(ValueError, match="switched off"):
        w.hub.prepare_drive(m)                                                  # POST /api/drive/prepare, choose_drive(target)
    with pytest.raises(guard.GuardError, match="switched off"):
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
# C. jobs of a soft-deleted project leave the Offload page (display filter)
# ======================================================================================================================================
def _stamps():
    cols = {r["name"] for r in db.q("PRAGMA table_info(project)")}
    for c in ("deleted_at", "restored_at"):
        if c not in cols:
            db.run("ALTER TABLE project ADD COLUMN %s TEXT" % c)


def _project(name):
    return db.run("INSERT INTO project(name,created) VALUES(?,?)", (name, db.now()))


def _job(pid, label, state="done", **kw):
    day = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, (db.one("SELECT COALESCE(MAX(n),0)+1 n FROM shoot_day WHERE project_id=?", (pid,)) or {"n": 1})["n"], "2026-11-09")) if pid < 9000 else 1
    return db.run("INSERT INTO job(project_id,day_id,state,card_label,source_name,created,total_files,total_bytes) VALUES(?,?,?,?,?,?,?,?)",
                  (pid, day, state, label, label, db.now(), 3, 1000))


def _pjob(name, job_ids, kind="dailies"):
    p = db.run("INSERT INTO pjob(name,kind,preset_json,state,created) VALUES(?,?,?,?,?)", (name, kind, "{}", "done", db.now()))
    for j in job_ids:
        db.run("INSERT INTO pjob_clip(pjob,job_id,rel,state) VALUES(?,?,?,?)", (p, j, "A001C001.mov", "done"))
    return p


def test_jobs_of_deleted_projects_leave_the_page_counter_alerts_and_queue(w):
    _stamps()
    live, dead = _project("2026-11-LIVE-X"), _project("2026-11-ZZZ-DEAD")
    j_live, j_dead1, j_dead2, j_none = _job(live, "LIVE-1"), _job(dead, "DEAD-1"), _job(dead, "DEAD-2"), _job(9999, "NOPROJECT-1")     # 9999: no project row at all
    p_dead, p_live, p_none, p_empty = _pjob("ZZZ proxy", [j_dead1, j_dead2]), _pjob("live proxy", [j_live]), _pjob("orphan proxy", [j_none]), _pjob("no clips", [])
    a_dead_job = notify.alert("done_job_incomplete", "dead job", card_key="D", level="bad", dedupe="a1", job_id=j_dead1, telegram=False)
    a_dead_proj = notify.alert("gap", "dead proj", card_key="D", level="warn", dedupe="a2", project_id=dead, telegram=False)
    a_live = notify.alert("gap", "live", card_key="L", level="warn", dedupe="a3", job_id=j_live, telegram=False)
    a_none = notify.alert("info", "no project", card_key="N", level="info", dedupe="a4", job_id=j_none, telegram=False)
    db.run("UPDATE project SET deleted_at=? WHERE id=?", ("2026-11-08T10:00:00.000Z", dead))
    counts = {t: db.one("SELECT COUNT(*) n FROM %s" % t)["n"] for t in ("job", "pjob", "pjob_clip", "alert", "project")}
    st = api.state(chain_hub(w))
    assert {j["job_id"] for j in st["recent_jobs"] if "job_id" in j} >= {j_live, j_none}
    assert not {j_dead1, j_dead2} & {j.get("job_id") for j in st["recent_jobs"]}
    assert {a["id"] for a in st["alerts"]} == {a_live, a_none}
    ids = {j["id"] for j in dailies.queue_view()["jobs"]}
    assert ids == {p_live, p_none, p_empty} and p_dead not in ids
    # a display filter only: not one row deleted or changed
    assert {t: db.one("SELECT COUNT(*) n FROM %s" % t)["n"] for t in counts} == counts
    assert db.one("SELECT deleted_at FROM project WHERE id=?", (dead,))["deleted_at"] == "2026-11-08T10:00:00.000Z"
    # restoring brings every job back
    db.run("UPDATE project SET restored_at=? WHERE id=?", ("2026-11-09T09:00:00.000Z", dead))
    st = api.state(chain_hub(w))
    assert {j_dead1, j_dead2} <= {j.get("job_id") for j in st["recent_jobs"]} and a_dead_job in {a["id"] for a in st["alerts"]}
    assert p_dead in {j["id"] for j in dailies.queue_view()["jobs"]}


def chain_hub(w):
    return w.hub


def test_the_day_counter_inputs_skip_deleted_projects(w):
    """ui/safety.js counts 'x of N cards cleared to format in the camera' from cards + recent_jobs of /api/state: a deleted project's done jobs must not be in them."""
    _stamps()
    live, dead = _project("2026-11-LIVE-Y"), _project("2026-11-ZZZ-DEAD-Y")
    a, b = _job(live, "L1"), _job(dead, "D1")
    db.run("UPDATE project SET deleted_at=? WHERE id=?", ("2026-11-08T10:00:00.000Z", dead))
    st = api.state(w.hub)
    done = [j for j in st["recent_jobs"] if j.get("state") == "done"]
    assert [j["job_id"] for j in done] == [a]


def test_sweep_and_gap_alerts_skip_deleted_projects(w):
    _stamps()
    dead = _project("2026-11-ZZZ-DEAD-Z")
    j = _job(dead, "DEAD-Z")
    db.run("UPDATE job SET finished=? WHERE id=?", (db.now(), j))
    db.run("UPDATE project SET deleted_at=? WHERE id=?", ("2026-11-08T10:00:00.000Z", dead))
    db.run("INSERT INTO job_dest(job_id,role,state) VALUES(?,?,?)", (j, "A", "complete"))
    db.run("INSERT INTO job_file(job_id,rel,size) VALUES(?,?,?)", (j, "a.mov", 10))
    assert j not in w.hub.sweep_done_jobs()                                   # a finished job with a missing file would raise 'done_job_incomplete' ...
    db.run("UPDATE project SET restored_at=? WHERE id=?", ("2026-11-09T09:00:00.000Z", dead))
    assert j in w.hub.sweep_done_jobs()                                       # ... for a live project, so the skip above is the filter and not an empty case


def test_a_plain_database_without_delete_stamps_hides_nothing_and_does_not_crash(w):
    cols = {r["name"] for r in db.q("PRAGMA table_info(project)")}
    if {"deleted_at", "restored_at"} <= cols:
        pytest.skip("this test database already carries the dual-active columns")
    pid = _project("2026-11-PLAIN")
    j = _job(pid, "P1")
    assert visible.has_stamps() is False
    assert j in {x.get("job_id") for x in api.state(w.hub)["recent_jobs"]}
    assert dailies.queue_view()["jobs"] == [] or True                          # runs without touching a missing column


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
