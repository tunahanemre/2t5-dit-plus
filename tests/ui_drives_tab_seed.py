"""Seeds a PRIVATE index database (DIT_DATA) for tests/ui_drives_tab.py. Plain folders stand in for drives; no disk image, no real volume.
ARCH05 gets two REAL archived lists (the server's own new_project mode), so archive browse / search run against the real routes.
usage: DIT_DATA=<private data dir> python tests/ui_drives_tab_seed.py <scratch dir for the fake mounts>"""
import os, shutil, sqlite3, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dit import diskindex

scratch = sys.argv[1]
ix = diskindex.DiskIndex()


def write(m, tree):
    for rel, n in tree.items():
        p = os.path.join(m, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(b"x" * n)


def drive(name, kind, days_ago, attached, tree, projects=()):
    """projects: [(project, tree)] oldest first; each is indexed, then archived with mode=new_project, then the folder is emptied for the next list."""
    m = os.path.join(scratch, name)
    key = None
    for project, old in projects:
        shutil.rmtree(m, ignore_errors=True)
        write(m, old)
        key = ix.see({"name": name, "mount": m, "hw_serial": None, "volume_uuid": "U-" + name, "capacity": 2 * 10 ** 12}, kind)
        assert ix.reindex(key, wait=True)["ok"]
        assert ix.reindex(key, wait=True, mode="new_project", project=project)["ok"]
    shutil.rmtree(m, ignore_errors=True)
    write(m, tree)
    key = ix.see({"name": name, "mount": m, "hw_serial": None, "volume_uuid": "U-" + name, "capacity": 2 * 10 ** 12}, kind)
    assert ix.reindex(key, wait=True)["ok"]
    ls = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days_ago * 86400))
    c = sqlite3.connect(ix.path)
    c.execute("UPDATE ix_drive SET last_seen=?, attached=? WHERE key=?", (ls, 1 if attached else 0, key))
    c.commit(); c.close()
    return key


cam = {"A001/A001C001_261108_R1AB.mov": 4000, "A001/A001C002_261108_R1AB.mov": 5000, "A001/A001C003_261108_R1AB.mov": 3000, "A001/A001C004_261108_R1AB.mp4": 2500, "A001/SOUND/S01T01.wav": 2000, "A001/README.txt": 300, "MEDIA/LUT.cube": 900}
first = {"2026-09-FIRST/DAY01/A001C001_260915_F1ST.mov": 7000, "2026-09-FIRST/DAY01/notes.txt": 120}
old = {"2026-10-OLD/DAY01/A001C009_261101_R1AB.mov": 5000, "2026-10-OLD/DAY01/A001C010_261101_R1AB.mov": 4000, "2026-10-OLD/DAY02/A001C011_261102_R1AB.mov": 6000, "2026-10-OLD/notes.txt": 200}
drive("ARCH05", "card", 3, False, {"2026-11-EXAMPLE/CLIP1.mov": 3000, "2026-11-EXAMPLE/CLIP2.mov": 4000, "notes.txt": 200},     # a 4TE## backup drive, stored as a card
      projects=[("2026-09-FIRST-FILM", first), ("2026-10-OLD-SPOT", old)])
drive("SONY-CARD-01", "card", 0, True, cam)                      # plugged in, idle
drive("EAGLE-SSD", "drive", 45, False, cam)                      # a backup drive, away 45 days
drive("STUDIO-ARCHIVE-A", "card", 3, False, {"x.mov": 100})
drive("ZZZ-TEST-CARD-1", "card", 120, False, {"x.mov": 100})
print("seeded", len(ix.drives()), "archives", len(ix.archives("U-ARCH05")))
