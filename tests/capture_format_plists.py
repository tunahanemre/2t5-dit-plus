"""Capture the golden `diskutil info -plist` / `diskutil list -plist` fixtures of SANDBOX DISK IMAGES ONLY (tests/fixtures/diskutil/*.json).

Run by hand when macOS changes its plists:  bin/test.sh is not needed,  ~/.2t5-dit/test-venv/bin/python tests/capture_format_plists.py
It creates its own disk images with tests/helpers.py (hdiutil, -nobrowse, a private mount root), reads their plists (read-only: info and list) and detaches them. It never reads a real
drive and never erases anything. The real-hardware plists (internal NVMe, SD card in a reader, CFexpress, Thunderbolt enclosure, Fusion) are NOT captured here: no agent touches real
drives. tests/test_format_drive.py derives those shapes from these captures by changing the fields the checks read, and says so."""
import json, os, plistlib, re, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import testenv  # noqa: F401
from helpers import Imgs, SANDBOX, sh
from dit import driveformat, drive_detect, volumes

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "diskutil")
SPECS = [("hfs_gpt", "HFS+J", "GPTSPUD"), ("exfat_gpt", "ExFAT", "GPTSPUD"), ("apfs_gpt", "APFS", "GPTSPUD"), ("exfat_mbr", "ExFAT", "MBRSPUD"), ("fat32_mbr", "MS-DOS FAT32", "MBRSPUD"),
         ("hfs_apm", "HFS+J", "SPUD"), ("hfs_nomap", "HFS+J", "NONE")]


def jsonable(o):
    return json.loads(json.dumps(o, default=lambda x: x.decode("latin1") if isinstance(x, bytes) else str(x)))


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="cap-", dir=SANDBOX)
    im = Imgs(root)
    try:
        for name, fs, layout in SPECS:
            img = os.path.join(root, name + ".dmg")
            vn = name.upper().replace("_", "-")
            sh("hdiutil", "create", "-size", "96m", "-fs", fs, "-volname", vn, "-type", "UDIF", "-layout", layout, img)
            mp = im.attach(name, img=img)
            dev = im.attached[name][0].replace("/dev/", "")
            v = volumes.probe(mp)
            info = driveformat._diskutil_info(mp)
            stores = info.get("APFSPhysicalStores") or []
            phys = [drive_detect.whole_disk(s["APFSPhysicalStore"]) for s in stores] or [drive_detect.whole_disk(info["DeviceIdentifier"])]
            winfos = {w: driveformat._diskutil_info(w) for w in phys}
            lists = {w: driveformat._diskutil_list(w) for w in phys}
            container_list = driveformat._diskutil_list(drive_detect.whole_disk(info["DeviceIdentifier"])) if stores else None
            fx = {"name": name, "v": jsonable(v), "info": jsonable(info), "winfos": jsonable(winfos), "lists": jsonable(lists), "container_list": jsonable(container_list)}
            json.dump(fx, open(os.path.join(OUT, name + ".json"), "w"), indent=1, sort_keys=True)
            print("captured", name, info.get("DeviceIdentifier"), info.get("FilesystemName"))
            im.detach(name)
    finally:
        im.cleanup()


if __name__ == "__main__":
    main()
