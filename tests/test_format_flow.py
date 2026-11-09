"""Format a backup drive: the flow on SANDBOX DISK IMAGES with a real erase of the image (spec 10.3). No real drive, no real card.

Images-only mode (DIT_FORMAT_IMAGES_ONLY=1) is on for every test here: only a sandbox image is ever eligible. The refusal matrix is in tests/test_format_drive.py."""
import json, os, time
import pytest
from conftest import new_project
from format_rig import Rig, uniq, FIXED_MTIME_NS
from dit import audit, config, db, driveformat

pytestmark = pytest.mark.needs_images


@pytest.fixture
def rig(w, monkeypatch):
    return Rig(w, monkeypatch)


def fsinfo(rig, mp_or_dev):
    return driveformat._diskutil_info(mp_or_dev)


def test_happy_path_hfs_to_exfat_and_back(rig):
    name = uniq("FZ")
    mp = rig.drive(name, fill=lambda m: rig.put(m, "stuff/a.bin", 5000))
    dev = rig.device_of(mp)
    old = fsinfo(rig, mp)
    pub, done, new = rig.format(mp, fs="ExFAT", project="Old project")
    assert done["state"] == "done", done
    res = done["result"]
    assert res["erased"] and res["mounted"] and "not a secure erase" in res["text"] and res["saved_list"]
    info = fsinfo(rig, dev)
    assert info["FilesystemName"] == "ExFAT" and info["VolumeName"] == new
    assert info["VolumeUUID"] != old["VolumeUUID"]                                                        # a new UUID: the index key changes
    assert not [n for n in os.listdir(done["new_mount"]) if not n.startswith(".")]                         # nothing of the old content
    acts = [a["a"] for a in rig.audit_actions()]
    assert acts.index("drive_format_review") < acts.index("drive_format_started") < acts.index("drive_format_done")
    assert audit.verify_chain()[0] if isinstance(audit.verify_chain(), tuple) else audit.verify_chain()
    # the saved list is browsable and kept
    arch = rig.idx.archives(rig.idx.drive_key_for({"volume_uuid": old["VolumeUUID"], "name": name}))
    assert arch and arch[0]["files"] == 2 and arch[0]["project"] == "Old project"                           # a.bin + the DIT+ sentinel file
    assert rig.idx.formats()[0]["old_name"] == name and rig.idx.formats()[0]["new_name"] == new
