"""Drive roles are his, set in the app (feat/drive-roles-in-app, 2026-11-10).

Requirement: no exclusion list; the app shows every drive and the user sets its role in the app.
  * no env or code list decides a drive's role: the old lists are read ONCE to seed defaults (STUDIO-SYS-01 = Ignore, STUDIO-SYS-02 = Ignore, A001 = Off limits)
  * the four Seagates (STUDIO-ARCHIVE-A / STUDIO-VAULT-B / STUDIO-VAULT-A / STUDIO-ARCHIVE-B), with the vault marker, are normal drives: the popup asks and Backup can be picked
  * Off limits (A001) is never read; format protection is independent of roles
  * every drive appears in /api/drives/all; the stale 'ignore' rows left by the old rule are cleared once
Sandbox only; the fake drives are disk images or plain folders."""
import os
import pytest
from dit import alldrives, choice, config, db, driveformat, guard, volumes

SEAGATES = {"STUDIO-ARCHIVE-A": "00000000-0000-0000-0000-000000000003", "STUDIO-VAULT-B": "00000000-0000-0000-0000-000000000004",
            "STUDIO-VAULT-A": "00000000-0000-0000-0000-000000000005", "STUDIO-ARCHIVE-B": "00000000-0000-0000-0000-000000000006"}


def _rows():
    return {r["name"]: r for r in db.q("SELECT * FROM drive_choice") if r["name"]}


def test_defaults_are_seeded_once_from_todays_rules_and_never_overwrite_his_later_choice(w):
    rows = _rows()
    assert rows["STUDIO-SYS-01"]["role"] == "ignore" and rows["STUDIO-SYS-01"]["source"] == "default"            # "STUDIO-SYS-01 is excluded always as a DIT target"
    assert rows["STUDIO-SYS-02"]["role"] == "ignore" and rows["STUDIO-SYS-02"]["source"] == "default"            # the live Google Drive mirror, Show only
    assert rows["A001"]["role"] == "off_limits" and rows["A001"]["source"] == "default"                  # "a001 is off limits"
    assert any(r["volume_uuid"] == "00000000-0000-0000-0000-000000000001" and r["role"] == "off_limits" for r in db.q("SELECT * FROM drive_choice"))
    assert not any(n in rows for n in SEAGATES), "the four Seagates start as 'choose': nothing is seeded for them"
    n0 = db.one("SELECT COUNT(*) n FROM drive_choice")["n"]
    assert choice.seed_roles() == 0 and db.one("SELECT COUNT(*) n FROM drive_choice")["n"] == n0             # once
    key = rows["STUDIO-SYS-01"]["drive_key"]
    choice.set_role(key, "target")                                                                  # he changes STUDIO-SYS-01 himself
    db.run("DELETE FROM setting WHERE key='role_seed_v2'")                                          # even with the flag gone the seed does not touch what he chose
    choice.seed_roles()
    assert _rows()["STUDIO-SYS-01"]["role"] == "target" and _rows()["STUDIO-SYS-01"]["source"] == "user"
    assert guard.excluded_name("STUDIO-SYS-01") is False                                                # no longer excluded by name: his role decides


def test_a_seagate_with_the_vault_marker_is_a_normal_drive_he_can_set_to_backup(w):
    for nm, uuid in SEAGATES.items():
        v = {"name": nm, "volume_name": nm, "volume_uuid": uuid, "mount": "/Volumes/" + nm, "capacity": 4 * 10**12}
        assert guard.system_refusal(None, nm, uuid=uuid) is None                                    # not 'system', not refused as a target
        assert choice.target_blocked(v) is None
        assert not guard.silent_system(nm, uuid=uuid)                                               # the popup asks
        sug, why = choice.suggest({**v, "mount": None}, "unclassified", "unknown")
        assert sug is None                                            # never "Ignore: it is one of your system drives"
    nm, uuid = "STUDIO-ARCHIVE-A", SEAGATES["STUDIO-ARCHIVE-A"]
    key = choice.remember({"name": nm, "volume_uuid": uuid, "capacity": 4 * 10**12}, "ignore")       # the stale 'Ignore' the old rule left behind
    assert w.hub._rechoose(key, "target")["role"] == "target"                                       # unplugged: remembered, applies at the next plug-in
    assert db.one("SELECT role FROM drive_choice WHERE drive_key=?", (key,))["role"] == "target"
    # never a card (cards are what gets formatted) and format protection is independent of the role
    assert choice.name_blocked(nm)
    with pytest.raises(ValueError):
        w.hub._rechoose(key, "card")


def test_the_seagate_image_with_a_vault_marker_is_prepared_as_a_backup_drive(w):
    from conftest import new_project
    from helpers import wait_for
    new_project(w)
    w.imgs.make("STUDIO-ARCHIVE-A", 96, "Journaled HFS+")
    mp = w.imgs.attach("STUDIO-ARCHIVE-A")
    wait_for(lambda: mp in w.hub.vols, 20, what="drive seen")
    open(os.path.join(mp, ".system-vault-id"), "w").write("{}")                                      # the marker that used to make it 'system'
    w.hub.prepare_drive(mp)                                                                         # the click: it works
    assert os.path.exists(os.path.join(mp, config.DRIVE_SENTINEL))
    assert w.hub.vols[mp]["kind"] == "drive"


def test_off_limits_is_never_read_and_cannot_be_prepared_or_proven(w, monkeypatch):
    calls = []
    monkeypatch.setattr(volumes, "probe", lambda m: calls.append(m) or None)
    m = os.path.join(w.root, "A001")
    os.makedirs(os.path.join(m, "DCIM"), exist_ok=True)
    w.hub._attach(m)
    assert calls == []                                                                              # not even probed
    v = w.hub.vols[m]
    assert v["kind"] == "system" and v["role"] == "off_limits"
    with pytest.raises(ValueError):
        w.hub.prepare_drive(m, role_click=True)                                                     # Off limits needs its role changed first, even on a click
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    assert guard.prove(m)                                                                           # a refusal text
    lst = alldrives.listing(w.hub)["drives"]
    a = next(d for d in lst if d["name"] == "A001")
    assert a["role"] == "off_limits" and a["group"] == "other" and a["selectable_as_target"] is False
    assert a["mount"] is None and a["free"] is None and a["uuid"] is None and a["capacity"] is None   # name and role only: nothing read, nothing shown


def test_ws01_and_ws02_are_ignored_by_default_and_the_boot_disk_is_refused(w):
    assert guard.excluded_name("STUDIO-SYS-01") and guard.role_of(None, "STUDIO-SYS-02") == "ignore"          # STUDIO-SYS-02 is the Drive copy: its own lock decides, its default role is only shown
    assert guard.system_refusal("/", "Macintosh HD")                                                # the boot disk: by device class, not by name
    assert guard.system_refusal(None, "A001")                                                       # Off limits is refused as a target until he changes it


def test_every_drive_is_listed_plugged_unplugged_ignored_off_limits_and_system(w):
    _pm = os.path.join(w.imgs.vols, "PLUGGED"); os.makedirs(_pm, exist_ok=True)      # a folder of the test, never a path under the real /Volumes
    w.hub.vols[_pm] = {"name": "PLUGGED", "mount": _pm, "kind": "needs_choice", "volume_uuid": "AAAAAAAA-0000-0000-0000-000000000001", "capacity": 10**12, "drive_key": "kplugged00000001"}
    choice.remember({"name": "STUDIO-VAULT-B", "volume_uuid": SEAGATES["STUDIO-VAULT-B"], "capacity": 4 * 10**12}, "target")
    db.run("UPDATE drive_choice SET last_seen='2026-11-09T10:00:00' WHERE name='STUDIO-VAULT-B'")
    lst = alldrives.listing(w.hub, lambda n, u, sr: driveformat.protected_name(n) or driveformat.protected_uuid(u, sr))["drives"]      # server.py hands the format check in (alldrives never imports driveformat)
    by = {d["name"]: d for d in lst}
    assert by["PLUGGED"]["role"] == "choose" and by["PLUGGED"]["plugged_in"] and by["PLUGGED"]["selectable_as_target"]
    sg = by["STUDIO-VAULT-B"]
    assert sg["role"] == "backup" and sg["plugged_in"] is False and sg["last_seen"] == "2026-11-09T10:00:00" and sg["selectable_as_target"]
    assert sg["format_protected"] is True                                                           # the format lists are separate from roles
    assert by["STUDIO-SYS-01"]["role"] == "ignore" and by["STUDIO-SYS-01"]["group"] == "other" and not by["STUDIO-SYS-01"]["selectable_as_target"]
    assert by["A001"]["role"] == "off_limits" and by["A001"]["group"] == "other"
    assert by["This Mac's system disk"]["role"] == "system" and by["This Mac's system disk"]["can_change_role"] is False
    assert [d["name"] for d in lst].index("PLUGGED") < [d["name"] for d in lst].index("A001")     # the main group first, the "Other drives" group after


def test_the_stale_ignore_left_by_the_old_system_rule_is_cleared_once_and_his_other_choices_stay(w):
    stale = choice.remember({"name": "STUDIO-VAULT-A", "volume_uuid": SEAGATES["STUDIO-VAULT-A"], "capacity": 4 * 10**12}, "ignore")
    mine = choice.remember({"name": "Some Drive", "volume_uuid": "BBBBBBBB-0000-0000-0000-000000000002", "capacity": 10**12}, "ignore")
    studio_sys_01 = _rows()["STUDIO-SYS-01"]["drive_key"]
    db.run("DELETE FROM setting WHERE key='role_repair_v2'")
    assert choice.repair_stale_system_ignores_once() == 1
    assert not db.one("SELECT 1 FROM drive_choice WHERE drive_key=?", (stale,))                    # asks again ("choose")
    assert db.one("SELECT 1 FROM drive_choice WHERE drive_key=?", (mine,))                         # an Ignore on a drive the old rule never named stays
    assert db.one("SELECT role FROM drive_choice WHERE drive_key=?", (studio_sys_01,))["role"] == "ignore"  # the seeded defaults stay
    assert choice.repair_stale_system_ignores_once() == 0                                          # idempotent


def test_format_protection_is_independent_of_roles_and_a_protected_uuid_needs_no_exclusion(w, monkeypatch):
    for nm, uuid in SEAGATES.items():
        assert driveformat.protected_name(nm)                                                      # by the format lists, not by any role
        choice.remember({"name": nm, "volume_uuid": uuid, "capacity": 10**12}, "target")           # a backup drive ...
        assert driveformat.protected_name(nm)                                                      # ... is still format-protected
    monkeypatch.setattr(driveformat, "PROTECTED_UUIDS", tuple(SEAGATES.values()))
    monkeypatch.setattr(config, "EXCLUDED_UUIDS", ())                                              # no exclusion list at all
    assert driveformat.lists_missing() is False, "four protected UUIDs and no exclusion must leave Format available"
    for u in SEAGATES.values():
        assert driveformat.protected_uuid(u)                                                       # never formattable
    monkeypatch.setattr(driveformat, "PROTECTED_UUIDS", ("not-a-uuid",))
    assert driveformat.lists_missing() is True                                                     # a malformed entry still fails closed


def test_a_role_set_to_ignore_or_off_limits_cannot_be_formatted_even_when_not_protected_by_name(w):
    key = choice.remember({"name": "PLAIN", "volume_uuid": "CCCCCCCC-0000-0000-0000-000000000003", "capacity": 10**12}, "off_limits")
    assert driveformat.protected_name("PLAIN") is False
    row = choice.find({"name": "PLAIN", "volume_uuid": "CCCCCCCC-0000-0000-0000-000000000003"})
    assert row["role"] == "off_limits" and key == row["drive_key"]
    assert guard.excluded_uuid("CCCCCCCC-0000-0000-0000-000000000003", include_ignore=False)       # Off limits: never read


def test_the_role_check_constraint_is_rebuilt_without_losing_rows(tmp_path):
    import sqlite3
    p = str(tmp_path / "old.db")
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE drive_choice(drive_key TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('card','target','ignore')), name TEXT, serial TEXT, volume_uuid TEXT, size INTEGER, fs TEXT, family TEXT, "
              "source TEXT NOT NULL DEFAULT 'user', chosen_at TEXT NOT NULL, last_seen TEXT)")
    c.execute("INSERT INTO drive_choice VALUES('k1','ignore','OLD',NULL,'U1',1,NULL,NULL,'user','2026-11-01T00:00:00',NULL)")
    c.commit(); c.close()
    db.init(p)
    assert db.one("SELECT name FROM drive_choice WHERE drive_key='k1'")["name"] == "OLD"
    db.run("INSERT INTO drive_choice(drive_key,role,name,source,chosen_at) VALUES('k2','off_limits','X','user','2026-11-10T00:00:00')")
    assert db.one("SELECT role FROM drive_choice WHERE drive_key='k2'")["role"] == "off_limits"
    db.init(p)                                                                                     # idempotent
    assert db.one("SELECT COUNT(*) n FROM drive_choice")["n"] == 2


def test_a_drive_table_row_without_a_role_is_choose_never_backup(w):
    """2026-11-10: the MacBook listed STUDIO-ARCHIVE-A / STUDIO-VAULT-B / STUDIO-SYS-04 as 'Backup' with no role row anywhere: they were only rows of the old drive table (prepared 2026-11-07). A listing must
    never claim a role nobody chose. They read 'choose' (the popup asks when they are plugged in), carry a plain note, and stay offered as targets because they have a drive row."""
    did = db.run("INSERT INTO drive(name,volume_uuid,sentinel_id,first_seen,last_seen) VALUES(?,?,?,?,?)", ("STUDIO-ARCHIVE-A", SEAGATES["STUDIO-ARCHIVE-A"], "2T5-DRIVE-x", "2026-11-07T17:36:37", "2026-11-07T17:40:36"))
    assert db.q("SELECT * FROM drive_choice WHERE volume_uuid=?", (SEAGATES["STUDIO-ARCHIVE-A"],)) == []
    row = next(d for d in alldrives.listing(w.hub)["drives"] if d["name"] == "STUDIO-ARCHIVE-A")
    assert row["role"] == "choose" and row["plugged_in"] is False and row["drive_id"] == did
    assert "earlier build" in row["why"] and "No role has been chosen" in row["why"] and "2026-11-07" in row["why"]
    assert row["selectable_as_target"] is True and row["can_change_role"] is True      # 2026-11-10: its role is his to set, plugged in or not (key d:ID)
