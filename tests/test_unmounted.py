"""Connected-but-not-mounted detection (dit/unmounted.py) and the dropdown options (dit/alldrives.backup_options). No disk, no diskutil: plists and rows are made up."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import testenv  # noqa: F401
from dit import alldrives, unmounted

PL = {"AllDisksAndPartitions": [
    {"DeviceIdentifier": "disk10", "Partitions": [
        {"DeviceIdentifier": "disk10s1", "Content": "EFI", "Size": 200000000, "VolumeName": "EFI"},
        {"DeviceIdentifier": "disk10s2", "Content": "Apple_HFS", "Size": 8000000000000, "VolumeName": "STUDIO-VAULT-A"}]},
    {"DeviceIdentifier": "disk11", "Partitions": [
        {"DeviceIdentifier": "disk11s2", "Content": "Apple_HFS", "Size": 8000000000000, "VolumeName": "STUDIO-ARCHIVE-B", "MountPoint": "/Volumes/STUDIO-ARCHIVE-B"}]},
    {"DeviceIdentifier": "disk12", "Partitions": [
        {"DeviceIdentifier": "disk12s2", "Content": "Apple_HFS", "Size": 4000000000000, "VolumeName": "STUDIO-SYS-77"}]},
    {"DeviceIdentifier": "disk13", "APFSVolumes": [
        {"DeviceIdentifier": "disk13s1", "VolumeName": "Fast SSD", "Size": 1000000000000}], "Partitions": [
        {"DeviceIdentifier": "disk13s2", "Content": "Apple_APFS", "Size": 1000000000000}]}]}


def test_only_unmounted_volumes_are_candidates():
    got = [c[0] for c in unmounted._candidates(PL)]
    assert got == ["disk10s2", "disk12s2", "disk13s1"], got           # EFI, the mounted volume and the APFS container are not candidates


def test_ws_system_drives_are_never_offered():
    assert unmounted.never_offer("STUDIO-SYS-01") and unmounted.never_offer("STUDIO-SYS-77") and unmounted.never_offer("STUDIO-SYS-04")
    assert not unmounted.never_offer("STUDIO-VAULT-A") and not unmounted.never_offer("STUDIO-VAULT-B") and not unmounted.never_offer("STUDIO-ARCHIVE-B")      # the real backup drives are not hidden by the never-a-card list


def test_match_by_uuid_then_name():
    items = [{"device": "disk10s2", "name": "STUDIO-VAULT-A", "uuid": "AAAA"}, {"device": "disk11s2", "name": "OTHER", "uuid": "BBBB"}]
    assert unmounted.match(items, "aaaa", "x")["device"] == "disk10s2"
    assert unmounted.match(items, None, "other")["device"] == "disk11s2"
    assert unmounted.match(items, "zzzz", "nothing") is None


def test_a_diskutil_that_does_not_answer_keeps_the_last_snapshot(monkeypatch):
    unmounted._cache.update(items=[{"device": "disk10s2", "name": "STUDIO-VAULT-A", "uuid": None, "fs": "hfs", "size": 1}], at=0.0, busy=True)
    monkeypatch.setattr(unmounted, "_plist", lambda args, timeout=20: None)
    unmounted._refresh()
    assert [x["name"] for x in unmounted._cache["items"]] == ["STUDIO-VAULT-A"]        # not "nothing is connected"


def test_mount_refuses_anything_that_is_not_a_volume_id():
    ok, text = unmounted.mount("../../etc", None, None)
    assert not ok and "not a volume" in text
    ok, text = unmounted.mount("disk1", None, None)
    assert not ok


def _row(name, role, **kw):
    d = {"key": "k" + name, "name": name, "role": role, "state": "absent", "plugged_in": False, "selectable_as_target": role in ("backup", "choose"), "drive_id": 1, "free": None, "free_at": None,
         "free_is_last_known": False, "mountable": False, "kind": None}
    d.update(kw)
    return d


def test_options_groups_order_and_exclusions():
    lst = [_row("STUDIO-VAULT-A", "backup", state="absent"), _row("READY", "backup", state="ready", plugged_in=True), _row("STUDIO-ARCHIVE-B", "backup", state="unmounted", mountable=True),
           _row("STUDIO-VAULT-B", "ignore", drive_id=7), _row("NEW", "choose", drive_id=None), _row("A001", "off_limits"), _row("CARD", "card"), _row("STUDIO-SYS-01", "ignore"),
           _row("This Mac's system disk", "system", key="boot")]
    got = alldrives.backup_options(lst)
    names = [o["name"] for o in got]
    assert names[:3] == ["READY", "STUDIO-ARCHIVE-B", "STUDIO-VAULT-A"], names               # ready, connected-not-mounted, not plugged in
    assert set(names[3:]) == {"STUDIO-VAULT-B", "NEW"}, names
    assert all(o["group"] == "other" and o["needs_role"] for o in got[3:])
    assert not {"A001", "CARD", "STUDIO-SYS-01", "This Mac's system disk"} & set(names)
