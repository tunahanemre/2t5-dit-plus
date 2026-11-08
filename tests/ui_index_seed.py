"""Seeds a PRIVATE index database (DIT_DATA) for tests/ui_index_remove.py. Plain folders stand in for drives; no disk image, no real volume.
usage: DIT_DATA=<private data dir> python tests/ui_index_seed.py <scratch dir for the fake mounts>"""
import os, sqlite3, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dit import diskindex

scratch = sys.argv[1]
ix = diskindex.DiskIndex()


def drive(name, kind, days_ago, attached, files=3):
    m = os.path.join(scratch, name)
    os.makedirs(m, exist_ok=True)
    for i in range(files):
        open(os.path.join(m, "clip%d.mov" % i), "wb").write(b"x" * (1000 + i))
    key = ix.see({"name": name, "mount": m, "hw_serial": None, "volume_uuid": "U-" + name, "capacity": 10 ** 12}, kind)
    assert ix.reindex(key, wait=True)["ok"]
    ls = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days_ago * 86400))
    c = sqlite3.connect(ix.path)
    c.execute("UPDATE ix_drive SET last_seen=?, attached=? WHERE key=?", (ls, 1 if attached else 0, key))
    c.commit(); c.close()
    return key


drive("STUDIO-ARCHIVE-A", "card", 3, False, 4)             # last night's bug: an archive drive stored as a card
drive("ARCH05", "card", 3, False, 2)
drive("SONY-CARD-01", "card", 0, True, 5)             # plugged in, idle
drive("EAGLE-SSD", "drive", 45, False, 3)
for i in range(1, 5):
    drive("ZZZ-TEST-CARD-%d" % i, "card", 120, False, 1)
print("seeded", len(ix.drives()))
