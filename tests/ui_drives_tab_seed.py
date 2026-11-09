"""Seeds a PRIVATE index database (DIT_DATA) for tests/ui_drives_tab.py. Plain folders stand in for drives; no disk image, no real volume.
usage: DIT_DATA=<private data dir> python tests/ui_drives_tab_seed.py <scratch dir for the fake mounts>"""
import os, sqlite3, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dit import diskindex

scratch = sys.argv[1]
ix = diskindex.DiskIndex()


def drive(name, kind, days_ago, attached, tree):
    m = os.path.join(scratch, name)
    for rel, n in tree.items():
        p = os.path.join(m, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(b"x" * n)
    key = ix.see({"name": name, "mount": m, "hw_serial": None, "volume_uuid": "U-" + name, "capacity": 2 * 10 ** 12}, kind)
    assert ix.reindex(key, wait=True)["ok"]
    ls = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days_ago * 86400))
    c = sqlite3.connect(ix.path)
    c.execute("UPDATE ix_drive SET last_seen=?, attached=? WHERE key=?", (ls, 1 if attached else 0, key))
    c.commit(); c.close()
    return key


cam = {"A001/A001C001_261108_R1AB.mov": 4000, "A001/A001C002_261108_R1AB.mov": 5000, "A001/A001C003_261108_R1AB.mov": 3000, "A001/SOUND/S01T01.wav": 2000, "A001/README.txt": 300, "MEDIA/LUT.cube": 900}
drive("ARCH05", "card", 3, False, {"2026-11-EXAMPLE/CLIP1.mov": 3000, "2026-11-EXAMPLE/CLIP2.mov": 4000, "notes.txt": 200})   # a 4TE## backup drive, stored as a card
drive("SONY-CARD-01", "card", 0, True, cam)                      # plugged in, idle
drive("EAGLE-SSD", "drive", 45, False, cam)                      # a backup drive, away 45 days
drive("STUDIO-ARCHIVE-A", "card", 3, False, {"x.mov": 100})
drive("ZZZ-TEST-CARD-1", "card", 120, False, {"x.mov": 100})
print("seeded", len(ix.drives()))
