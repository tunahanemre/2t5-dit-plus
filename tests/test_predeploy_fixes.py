"""2026-11-09 pre-deploy fixes: (1) Prepare refuses a system volume, (2) one-time cleanup of backup-drive answers that old seeding invented, (4) 2.35:1 first in the player's aspect list.
Review round 2026-11-09 (sec-1..3, cd-1..8, ops-1..5, dp-2/3): the caller's path is not trusted, names are compared in normalised form, a system volume is never a destination.
No disk image: plain directories and faked probe facts (the helpers of test_drive_ask_once)."""
import os
import re
import pytest
from dit import audit, chain, choice, config, db, guard, volumes
from test_drive_ask_once import ask, _vol, FACTS, REMOUNTS     # noqa: F401  (fixture + helpers)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYSTEM = ("STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-VAULT-A", "STUDIO-VAULT-B", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B", "ARCH05", "ARCH09")
SYSTEM_TEXT = "is one of your system drives: it is never a backup drive. Nothing was written to it. Choose Ignore, or use another drive."


@pytest.fixture
def sysvols(monkeypatch):
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM)


# ---- 1. Prepare refuses a system volume ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["STUDIO-ARCHIVE-A", "STUDIO-VAULT-B", "STUDIO-SYS-04", "ARCH05", "STUDIO-SYS-04 1", "studio-sys-04", "STUDIO-SYS-04 1 2", "ＳＴＵＤＩＯ-STUDIO-SYS-04"])
def test_prepare_refuses_a_system_volume_and_writes_nothing(ask, sysvols, name):
    w = ask
    m = _vol(w, name, uuid="U-" + name)
    before = sorted(os.listdir(m))
    with pytest.raises(ValueError) as e:
        w.hub.prepare_drive(m)
    assert SYSTEM_TEXT in str(e.value)
    assert sorted(os.listdir(m)) == before and not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    assert db.one("SELECT 1 FROM drive_choice WHERE name=?", (name,)) is None


def test_the_low_level_writer_refuses_too(ask, sysvols):
    m = _vol(ask, "STUDIO-ARCHIVE-B")
    with pytest.raises(guard.GuardError, match="system drives"):
        volumes.prepare_drive(m, "TOKEN")
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_the_low_level_writer_also_checks_it_is_a_mounted_root(ask, monkeypatch):
    m = _vol(ask, "BACKUP-OK")
    sub = os.path.join(m, "Projects"); os.makedirs(sub)
    with pytest.raises(guard.GuardError, match="mounted"):
        volumes.prepare_drive(sub, "TOKEN")
    assert os.listdir(sub) == [] and not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_choose_and_rechoose_routes_refuse_a_system_volume(ask, monkeypatch):
    w = ask
    m = _vol(w, "LATE-SYS", uuid="UUID-S4", dirs=["Projects"])
    w.hub.ignore.pop(m, None); w.hub._attach(m)                  # not (yet) a configured system volume: it asks, like any new drive
    key = w.hub.vols[m].get("drive_key")
    assert key and w.hub.vols[m]["kind"] == "needs_choice"
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM + ("LATE-SYS",))       # ... and then the list knows it (a late-configured system drive)
    with pytest.raises(ValueError, match="system drives"):
        w.hub.choose_drive(key, "target")                       # the Prepare button of the new-drive ask
    choice.remember(w.hub.vols[m], "ignore", "user")
    with pytest.raises(ValueError, match="system drives"):
        w.hub._rechoose(key, "target")                          # a remembered answer changed from Setup -> Drives, plugged in
    assert db.one("SELECT role FROM drive_choice WHERE drive_key=?", (key,))["role"] == "ignore"
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_rechoose_target_on_an_unplugged_system_drive_raises_and_the_role_stays(ask, sysvols):
    """ops-1: the unplugged branch of _rechoose had no test (removing it left the suite green)."""
    w = ask
    _choice_row("k-unplugged", "STUDIO-ARCHIVE-A", "user", role="ignore")
    assert not any(v.get("drive_key") == "k-unplugged" for v in w.hub.vols.values())
    with pytest.raises(ValueError, match="system drives"):
        w.hub._rechoose("k-unplugged", "target")
    assert db.one("SELECT role FROM drive_choice WHERE drive_key='k-unplugged'")["role"] == "ignore"
    r = w.hub._rechoose("k-unplugged", "ignore")                           # other roles are not touched by the new guard
    assert r["ok"]


def test_an_ordinary_drive_can_still_be_prepared(ask, sysvols):
    w = ask
    m = _vol(w, "BACKUP-OK", uuid="UUID-OK")
    w.hub.prepare_drive(m)
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_a_real_backup_drive_named_4TEX01_or_2T5_something_can_be_prepared(ask, sysvols):
    """His external backup drives are named 4TEX01, 4TEX02: the card-name regex must NOT block Prepare (only the configured system list and the system sentinels do)."""
    w = ask
    for nm in ("4TEX01", "4TEX02", "2T5-OLD-BACKUP"):
        m = _vol(w, nm, uuid="U-" + nm)
        w.hub.prepare_drive(m)
        assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL)), nm


# ---- sec-1: the caller's path is not trusted -------------------------------------------------------------------------------------------------
def test_prepare_refuses_a_folder_inside_a_volume_and_a_dot_path(ask, sysvols):
    w = ask
    m = _vol(w, "BACKUP-OK", uuid="U-OK", dirs=["Projects"])
    for bad in (os.path.join(m, "Projects"), os.path.join(m, "Projects") + "/", os.path.join(m, "Projects", "..", "Projects")):
        with pytest.raises(ValueError, match="not the root of a mounted drive"):
            w.hub.prepare_drive(bad)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL)) and not os.path.exists(os.path.join(m, "Projects", config.DRIVE_SENTINEL))
    w.hub.prepare_drive(m + "/.")                                # the volume root itself, spelled with a dot: resolves to the volume, name read from the resolved path
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_a_dot_path_on_a_system_volume_is_still_refused(ask, sysvols):
    w = ask
    m = _vol(w, "STUDIO-SYS-04", uuid="U-S4")
    with pytest.raises(ValueError, match="system drives"):
        w.hub.prepare_drive(m + "/.")
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_a_symlink_to_a_system_volume_is_resolved_and_refused(ask, sysvols):
    w = ask
    m = _vol(w, "STUDIO-SYS-04", uuid="U-S4")
    link = os.path.join(w.root, "Totally-Fine")
    os.symlink(m, link)
    with pytest.raises(ValueError, match="system drives"):
        w.hub.prepare_drive(link)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_a_mounted_root_this_hub_does_not_know_is_refused(ask, monkeypatch, tmp_path):
    w = ask
    other = tmp_path / "ELSEWHERE"; other.mkdir()               # a real directory that the fake ismount accepts, but outside the hub's scan root and not attached
    FACTS[str(other)] = {"name": "ELSEWHERE"}
    with pytest.raises(ValueError, match="not a drive this app has seen"):
        w.hub.prepare_drive(str(other))
    assert os.listdir(other) == []


def test_the_server_route_passes_the_body_mount_to_the_guarded_writer():
    src = open(os.path.join(ROOT, "server.py")).read()
    assert "HUB.prepare_drive(body[\"mount\"]" in src            # the guard lives in Hub.prepare_drive, not in the route


# ---- sec-2: system sentinels, whatever the volume is called ----------------------------------------------------------------------------------
@pytest.mark.parametrize("marker", [".system-mount-sentinel", ".system-vault-id"])
def test_prepare_refuses_a_volume_that_carries_a_system_sentinel_even_when_renamed(ask, marker):
    w = ask
    m = _vol(w, "Untitled", uuid="U-REN", markers=[marker])      # nothing in any list: renamed STUDIO-SYS-04 / STUDIO-VAULT-A
    with pytest.raises(ValueError, match="system drives"):
        w.hub.prepare_drive(m)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    with pytest.raises(guard.GuardError, match="system drives"):
        volumes.prepare_drive(m, "T")


# ---- sec-3 / cd-3: names are compared in a normalised form ----------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["STUDIO-SYS-04", "studio-sys-04", " STUDIO-SYS-04 ", "STUDIO-SYS-04  ", "STUDIO-SYS-04 1", "STUDIO-SYS-04 1 2", "STUDIO-SYS-04 12", "ＳＴＵＤＩＯ-ＳＹＳ-04", "STUDIO-SYS-04 1"])
def test_system_and_excluded_names_are_matched_in_normalised_form(monkeypatch, name):
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", ("STUDIO-SYS-04",))
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ("STUDIO-SYS-04",))
    assert guard.system_volume_name(name) and guard.excluded_name(name)


def test_normalisation_does_not_widen_the_match(monkeypatch):
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", ("STUDIO-SYS-04",))
    for nm in ("STUDIO-SYS-040", "STUDIO-SYS-0", "XSTUDIO-SYS-04", "STUDIO-SYS-04-copy", "BACKUP", ""):
        assert not guard.system_volume_name(nm), nm
    assert guard.base_name("STUDIO-SYS-04 1") == "STUDIO-SYS-04"          # the display form is unchanged


# ---- cd-4: the probed volume label counts, not only the mount name ----------------------------------------------------------------------------
def test_prepare_checks_the_probed_volume_label_not_just_the_mount_name(ask, sysvols):
    w = ask
    m = _vol(w, "Untitled", uuid="U-LBL")
    FACTS[m]["volume_name"] = "STUDIO-ARCHIVE-A"                      # the mount folder says Untitled; the filesystem label says STUDIO-ARCHIVE-A
    with pytest.raises(ValueError, match="system drives"):
        w.hub.prepare_drive(m)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


# ---- dp-2: a system volume is never a destination -------------------------------------------------------------------------------------------
def _v(w, name, **kw):
    m = os.path.join(w.root, name)
    os.makedirs(m, exist_ok=True)
    return {"mount": m, "name": name, "volume_name": name, "internal": False, "disk_image": False, **kw}


def test_a_system_volume_is_classified_system_even_with_a_drive_sentinel(ask, sysvols):
    w = ask
    v = _v(w, "STUDIO-SYS-04")
    kind, why = volumes.classify(v)                                                    # no sentinel: silently "system" (post-deploy 2026-11-09), never offered as a destination
    assert kind == "system" and "never a card or a backup drive" in why and "Prepare" not in why
    open(os.path.join(v["mount"], config.DRIVE_SENTINEL), "w").write("TOKEN\n")        # an old sentinel on it does not make it a drive
    kind, why = volumes.classify(v)
    assert kind == "system" and "never a card or a backup drive" in why and "Prepare" not in why
    v2 = _v(w, "Renamed STUDIO-SYS-04 1", volume_name="STUDIO-SYS-04")                              # the label counts too
    open(os.path.join(v2["mount"], config.DRIVE_SENTINEL), "w").write("TOKEN\n")
    assert volumes.classify(v2)[0] == "system"


def test_the_drive_copy_volume_keeps_its_own_behaviour(ask, monkeypatch):
    """The Drive-copy volume (STUDIO-SYS-02, role D) is a system volume by name AND the Drive copy: it keeps its lock (drive_copy_enabled) and its own refusal, as on 6220d28."""
    w = ask
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM + ("DRV_D",))
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "DRV_D")
    m = _vol(w, "DRV_D", uuid="U-DRVD")
    db.set_setting("drive_copy_enabled", False)
    assert guard.system_refusal(m, "DRV_D") and guard.system_refusal(m, "DRV_D 1")             # locked: refused with its own text (post-deploy 2026-11-09: target_allowed False before the click)
    assert "Drive copy (DRV_D) is switched off" in guard.system_refusal(m, "DRV_D")
    assert not guard.system_refusal(m, "DRV_D") or "system drives" not in guard.system_refusal(m, "DRV_D")      # not the system-drive text
    db.set_setting("drive_copy_enabled", False)
    with pytest.raises(ValueError, match=r"Drive copy \(DRV_D\) is switched off"):         # its own refusal, not the system text
        w.hub.prepare_drive(m)
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    kind, why = volumes.classify(_v(w, "DRV_D"))
    assert kind == "system" and "Drive copy is switched off" in why                          # locked: silently system (post-deploy 2026-11-09), never asked, never a button
    assert choice.target_blocked({"mount": m, "name": "DRV_D", "volume_name": "DRV_D"}) is not None      # ... and target_allowed is False before any click
    db.set_setting("drive_copy_enabled", True)
    assert choice.target_blocked({"mount": m, "name": "DRV_D", "volume_name": "DRV_D"}) is None
    kind, why = volumes.classify(_v(w, "DRV_D"))
    assert kind == "unclassified" and "Prepare it as a destination" in why                   # switched on: reachable for Prepare, as on 6220d28
    w.hub.prepare_drive(m)
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    kind, why = volumes.classify(_v(w, "DRV_D"))
    assert kind == "drive" and "drive sentinel" in why                                       # with the sentinel it is a drive again
    v1 = _v(w, "DRV_D 1"); open(os.path.join(v1["mount"], config.DRIVE_SENTINEL), "w").write("T\n")
    assert volumes.classify(v1)[0] == "drive"                                 # the ' N' suffix is still the same volume
    assert choice.target_blocked({"mount": m, "name": "DRV_D", "volume_name": "DRV_D"}) is None


# ---- UI contract: target_allowed / target_blocked_why ---------------------------------------------------------------------------------------
def test_pending_remembered_and_state_rows_carry_target_allowed(ask, monkeypatch):
    w = ask
    ok = _vol(w, "BACKUP-OK", uuid="U-OK")
    sysm = _vol(w, "LATE-SYS", uuid="U-S4", dirs=["Projects"])
    for m in (ok, sysm):
        w.hub.ignore.pop(m, None); w.hub._attach(m)
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM + ("LATE-SYS",))
    by = {p["name"]: p for p in w.hub.pending_drives()}
    assert by["BACKUP-OK"]["target_allowed"] is True and by["BACKUP-OK"]["target_blocked_why"] is None
    assert "LATE-SYS" not in by                                   # a volume the list now knows is never listed as waiting (post-deploy 2026-11-09) ...
    s = choice.pending_item(w.hub.vols[sysm])                     # ... but the row builder still carries the contract fields
    assert s["target_allowed"] is False and s["target_blocked_why"] == guard.SYSTEM_DRIVE_TEXT % "LATE-SYS"
    assert s["target_blocked_why"] == "LATE-SYS is one of your system drives: it is never a backup drive. Nothing was written to it. Choose Ignore, or use another drive."
    _choice_row("k-r1", "STUDIO-ARCHIVE-A", "user", role="ignore")
    _choice_row("k-r2", "BACKUP-Z", "user", role="target")
    rem = {r["name"]: r for r in choice.remembered(w.hub)}
    assert rem["STUDIO-ARCHIVE-A"]["target_allowed"] is False and rem["STUDIO-ARCHIVE-A"]["target_blocked_why"] == guard.SYSTEM_DRIVE_TEXT % "STUDIO-ARCHIVE-A"
    assert rem["BACKUP-Z"]["target_allowed"] is True and rem["BACKUP-Z"]["target_blocked_why"] is None
    # the per-volume rows of /api/state (the unclassified ones otherCard renders)
    from dit import api
    u = _vol(w, "MYSTERY", uuid="U-MY"); FACTS[u]["kind"] = None
    w.hub.vols[u] = {**FACTS[u], "kind": "unclassified", "why": "unknown drive"}
    w.hub.vols[sysm] = {**FACTS[sysm], "kind": "unclassified", "why": "unknown drive"}
    rows = {c["name"]: c for c in api.state(w.hub)["cards"] if c["type"] == "unclassified"}
    assert rows["MYSTERY"]["target_allowed"] is True and rows["MYSTERY"]["target_blocked_why"] is None
    assert rows["LATE-SYS"]["target_allowed"] is False and "system drives" in rows["LATE-SYS"]["target_blocked_why"]


# ---- 2. one-time cleanup of wrongly seeded backup drives ----------------------------------------------------------------------------------
def _choice_row(key, name, source, role="target", uuid=None):
    db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           (key, role, name, None, uuid or key, 10**12, None, None, source, db.now(), db.now()))


def test_cleanup_removes_only_seeded_system_or_excluded_rows_logs_them_and_runs_once(w, monkeypatch):
    # "STUDIO-ARCHIVE-A" has NO 2T5- prefix: only the configured system list can catch it (cd-7); 4TEX01 / 2T5-OLD-BACKUP match only the card regex: they stay (ops-2)
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM + ("STUDIO-ARCHIVE-A", "Weird Name"))
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ("EXCL-1",))
    monkeypatch.setattr(config, "EXCLUDED_UUIDS", ("UUID-EXC",))
    db.run("DELETE FROM drive_choice")
    db.run("DELETE FROM setting WHERE key='drive_choice_cleanup_1'")
    _choice_row("k-wa", "STUDIO-ARCHIVE-A", "seed")
    _choice_row("k-wa2", "STUDIO-ARCHIVE-A", "seed")                       # system list only
    _choice_row("k-wn", "weird name 1", "seed")                   # system list only, case + suffix
    _choice_row("k-bb", "STUDIO-VAULT-B", "seed")
    _choice_row("k-s4", "STUDIO-SYS-04 1", "seed")                    # macOS suffix: still STUDIO-SYS-04
    _choice_row("k-ex", "EXCL-1", "seed")
    _choice_row("k-eu", "Renamed", "seed", uuid="UUID-EXC")       # excluded by UUID
    _choice_row("k-4t", "4TEX01", "seed")                         # regex-only: his real external backup drive: STAYS
    _choice_row("k-4b", "2T5-OLD-BACKUP", "seed")                 # regex-only: STAYS
    _choice_row("k-ok", "BACKUP-X", "seed")                       # a real old backup drive: stays
    _choice_row("k-me", "STUDIO-ARCHIVE-A", "user")                    # HE chose this one himself with the same name: stays
    _choice_row("k-pr", "STUDIO-SYS-04", "prepared")                  # his own Prepare click: stays
    before_rows = {r["drive_key"]: dict(r) for r in db.q("SELECT * FROM drive_choice")}
    n = choice.cleanup_seeded_once()
    assert n == 7
    left = {r["drive_key"] for r in db.q("SELECT drive_key FROM drive_choice")}
    assert left == {"k-4t", "k-4b", "k-ok", "k-me", "k-pr"}
    assert {r["drive_key"]: dict(r) for r in db.q("SELECT * FROM drive_choice")} == {k: before_rows[k] for k in left}      # the survivors are untouched, field by field
    logged = {a["key"]: a for a in audit.tail(200) if a.get("a") == "drive_choice_cleanup"}
    assert set(logged) == {"k-wa", "k-wa2", "k-wn", "k-bb", "k-s4", "k-ex", "k-eu"}
    for k, a in logged.items():
        assert a["row"] == before_rows[k]                         # the whole row, so it can be restored (ops-5: the recipe is in the docstring)
    assert "INSERT INTO drive_choice" in choice.cleanup_seeded_once.__doc__
    # once per Mac: a row that appears later (or is seeded again) is not touched by a second run
    _choice_row("k-late", "STUDIO-VAULT-A", "seed")
    assert choice.cleanup_seeded_once() == 0
    assert db.one("SELECT 1 FROM drive_choice WHERE drive_key='k-late'")
    assert db.get_setting("drive_choice_cleanup_1")


def test_cleanup_with_empty_lists_does_nothing_and_leaves_the_flag_unset(w, monkeypatch):
    """cd-2/ops-3: the maintainer env file is missing -> nothing can be judged. A later start with the lists present must still clean."""
    db.run("DELETE FROM drive_choice"); db.run("DELETE FROM setting WHERE key='drive_choice_cleanup_1'")
    _choice_row("k-wa", "STUDIO-ARCHIVE-A", "seed")
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", ())
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ())
    assert choice.cleanup_seeded_once() == 0
    assert db.one("SELECT 1 FROM drive_choice WHERE drive_key='k-wa'")
    assert not db.get_setting("drive_choice_cleanup_1")                        # NOT stamped
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM)
    assert choice.cleanup_seeded_once() == 1
    assert db.one("SELECT 1 FROM drive_choice WHERE drive_key='k-wa'") is None
    assert db.get_setting("drive_choice_cleanup_1")


def test_cleanup_touches_no_volume(ask, sysvols, monkeypatch):
    w = ask
    m = _vol(w, "STUDIO-ARCHIVE-A", uuid="U-WA", markers=[".system-vault-id"])
    before = sorted(os.listdir(m))
    db.run("DELETE FROM drive_choice"); db.run("DELETE FROM setting WHERE key='drive_choice_cleanup_1'")
    _choice_row("k-wa", "STUDIO-ARCHIVE-A", "seed", uuid="U-WA")
    monkeypatch.setattr(volumes, "remount_readonly", lambda v: (_ for _ in ()).throw(AssertionError("the cleanup must not touch a volume")))
    assert choice.cleanup_seeded_once() == 1
    assert sorted(os.listdir(m)) == before and not REMOUNTS


def _restart_hub(w):
    """Stop the fixture's hub and start a fresh one on the same database (a real restart). The fixture's teardown stops the new one."""
    w.hub.stop(); w.hub.watcher.join(6); w.hub.house.join(1)
    w.hub = chain.Hub(volumes_dir=w.imgs.vols)
    w.hub.start()
    return w.hub


def test_a_real_start_runs_the_cleanup(w, monkeypatch):
    """cd-8: not a source-text check. A seeded system row is gone after Hub.start() on that database."""
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM)
    db.run("DELETE FROM drive_choice"); db.run("DELETE FROM setting WHERE key='drive_choice_cleanup_1'")
    _choice_row("k-wa", "STUDIO-ARCHIVE-A", "seed")
    _choice_row("k-ok", "BACKUP-X", "seed")
    _restart_hub(w)
    assert db.one("SELECT 1 FROM drive_choice WHERE drive_key='k-wa'") is None and db.one("SELECT 1 FROM drive_choice WHERE drive_key='k-ok'")
    assert db.get_setting("drive_choice_cleanup_1")


def test_start_completes_when_the_cleanup_or_the_seeding_raises(w, monkeypatch):
    """cd-1/ops-4: a failing audit log or a locked database in the cleanup must not keep the server down; the flag is not stamped."""
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM)
    db.run("DELETE FROM drive_choice"); db.run("DELETE FROM setting WHERE key='drive_choice_cleanup_1'")
    _choice_row("k-wa", "STUDIO-ARCHIVE-A", "seed")
    monkeypatch.setattr(choice, "cleanup_seeded_once", lambda: (_ for _ in ()).throw(RuntimeError("audit log locked")))
    monkeypatch.setattr(choice, "seed_once", lambda: (_ for _ in ()).throw(RuntimeError("db is locked")))
    hub = _restart_hub(w)
    assert hub.watcher is not None and hub.watcher.is_alive() and hub.house.is_alive()      # start() ran to its end
    assert db.one("SELECT 1 FROM drive_choice WHERE drive_key='k-wa'") and not db.get_setting("drive_choice_cleanup_1")
    monkeypatch.undo()
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM)
    assert choice.cleanup_seeded_once() == 1                    # the next start would try again and succeed


def test_drive_choice_is_local_to_each_mac():
    """dual/repl do not replicate drive_choice, so each Mac cleans its own rows and nothing travels (checked in the source, not assumed)."""
    for fn in ("repl.py", "dual.py"):
        assert "drive_choice" not in open(os.path.join(ROOT, "dit", fn)).read(), fn


# ---- 4. 2.35:1 first ------------------------------------------------------------------------------------------------------------------------
def test_player_aspect_list_is_sorted_by_value_with_2_35_present():
    src = open(os.path.join(ROOT, "ui", "player.js")).read()
    m = re.search(r"const RATIOS = \[(.*?)\];", src)
    labels = re.findall(r"\['([^']+)',", m.group(1))
    assert "2.35:1" in labels and labels.index("2.35:1") + 1 == labels.index("2.39:1")
    assert "2.39:1" in labels and labels.count("2.35:1") == 1
    assert labels == ["9:16", "4:5", "1:1", "4:3", "16:9", "1.85:1", "2:1", "2.35:1", "2.39:1"]
    assert "['2.35:1', 2.35," in m.group(1)


def test_no_other_shipped_file_lists_aspect_presets():
    """Where else could a frame-line / mask / crop preset list live? Only the player has one; a second list would have to start with 2.35:1 as well."""
    for top in ("ui", "dit", "app"):
        for dp, dns, fns in os.walk(os.path.join(ROOT, top)):
            dns[:] = [d for d in dns if d not in ("vendor", "node_modules", "wailsjs", "dist")]
            for fn in fns:
                if fn.endswith((".js", ".py", ".go", ".html")) and fn != "player.js":
                    t = open(os.path.join(dp, fn), errors="replace").read()
                    assert not re.search(r"['\"]2\.39:1['\"]|['\"]1\.85:1['\"]", t), "%s lists aspect presets: put 2.35:1 first there too" % os.path.join(dp, fn)
