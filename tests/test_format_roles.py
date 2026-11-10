"""Format and drive roles (feat/drive-roles-in-app, 2026-11-10). The maintainer's HARD rule: a card is NEVER formatted by DIT+. Format exists only for BACKUP drives, behind every existing gate.
  * a drive whose role is Camera card is refused by Format
  * a drive set to Ignore or Off limits is refused by Format
  * a Backup drive whose UUID is in DIT_FORMAT_PROTECTED_UUIDS (the four Seagates) is refused by Format, whatever its role
  * a protected UUID does not need to be in any exclusion list for that (the roles replaced the lists)
Sandbox only; the fake drive is a disk image (the rig of test_format_drive.py)."""
import pytest
from dit import choice, db, driveformat as df
from test_format_drive import rig, ev, codes, refused_first, uniq  # noqa: F401


def _uuid(rig, mp):
    return df.read_facts(rig.vol(mp))["volume_uuid"]


def test_a_camera_card_role_is_refused_by_format(rig):
    mp = rig.drive(uniq("FR"))
    v = rig.vol(mp)
    choice.remember({**v, "volume_uuid": _uuid(rig, mp)}, "card")
    assert codes(ev(rig, mp))[0] == "card_remembered"
    refused_first(rig, mp, "card_remembered")                                 # no choices, arm refused, nothing erased


@pytest.mark.parametrize("role", ["ignore", "off_limits"])
def test_ignore_and_off_limits_are_refused_by_format(rig, role):
    mp = rig.drive(uniq("FS"))
    v = rig.vol(mp)
    choice.remember({**v, "volume_uuid": _uuid(rig, mp)}, role)
    assert "kind_ignore" in codes(ev(rig, mp))
    assert rig.erase_calls == []


def test_a_protected_uuid_backup_drive_is_refused_by_format_even_with_no_exclusion_list(rig, monkeypatch):
    mp = rig.drive(uniq("FT"))
    v = rig.vol(mp)
    uid = _uuid(rig, mp)
    choice.remember({**v, "volume_uuid": uid}, "target")                      # he chose it as a BACKUP drive
    assert "protected_uuid" not in codes(ev(rig, mp))                          # an ordinary backup drive is not refused by this gate ...
    monkeypatch.setattr(df, "PROTECTED_UUIDS", frozenset(df.PROTECTED_UUIDS) | {uid.upper()})      # ... the four Seagates are, by their UUID in DIT_FORMAT_PROTECTED_UUIDS
    from dit import config
    monkeypatch.setattr(config, "EXCLUDED_UUIDS", ())                          # no exclusion list at all: the protection stands on its own
    assert "protected_uuid" in codes(ev(rig, mp))
    refused_first(rig, mp, codes(ev(rig, mp))[0])
    assert rig.erase_calls == []
