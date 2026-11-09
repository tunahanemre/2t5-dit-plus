"""Seeds a PRIVATE index (DIT_DATA) and one real thumbnail for tests/ui_browser.py. Plain folders stand in for drives; no disk image, no real volume.
Run AFTER tests/ui_safety_seed.py (that one makes the copied cards A01 to A03). usage: DIT_DATA=<root>/data HOME=<root> python tests/ui_browser_seed.py <root> <scratch dir for the fake mounts>
SONY-CARD-01  plugged in: A001 (clips + SOUND), MEDIA, DOCS, and BIG (1,200 small files, more than the 500 a folder level shows)
EAGLE-SSD     not plugged in (45 days): a deep tree with real dates, sizes and kinds
ARCH05         not plugged in: two REAL archived lists (the server's own new_project mode) and a live list"""
import os, shutil, sqlite3, struct, sys, time, zlib
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dit import diskindex

root, scratch = sys.argv[1], sys.argv[2]
ix = diskindex.DiskIndex()
DAY = 86400
T0 = time.mktime(time.strptime("2026-11-08 12:00:00", "%Y-%m-%d %H:%M:%S"))


def write(m, tree):
    for rel, spec in tree.items():
        n, days = spec if isinstance(spec, tuple) else (spec, 0)
        p = os.path.join(m, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(b"x" * n)
        t = T0 - days * DAY
        os.utime(p, (t, t))


def drive(name, kind, days_ago, attached, tree, projects=()):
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
    ls = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days_ago * DAY))
    c = sqlite3.connect(ix.path)
    c.execute("UPDATE ix_drive SET last_seen=?, attached=? WHERE key=?", (ls, 1 if attached else 0, key))
    c.commit(); c.close()
    return key


cam = {}
for i in range(1, 41):
    cam["A001/A001C%03d_261108_R1AB.mov" % i] = (3_000_000 if i == 1 else 2000 + i * 37, i % 4)
for i in range(1, 6):
    cam["A001/SOUND/S01T%02d.wav" % i] = (1500 + i, 1)
cam["A001/README.txt"] = (300, 2)
cam["A001/clip_without_facts.mp4"] = (5000, 3)
cam["MEDIA/LUT.cube"] = (900, 30)
cam["MEDIA/stills/pic1.jpg"] = (4_000_000, 10)
cam["MEDIA/stills/pic2.jpg"] = (700, 11)
cam["MEDIA/stills/deep/er/still3.png"] = (800, 12)
cam["DOCS/call-sheet.pdf"] = (2_500_000, 20)
cam["DOCS/notes.md"] = (120, 60)
cam["A001/a-very-long-camera-original-file-name-that-needs-the-middle-cut-A001C099_261108_R1AB_final_v3.mov"] = (4444, 0)
for i in range(1200):
    cam["BIG/f%04d.mov" % i] = (10 + i % 7, i % 90)
eagle = {"2026-09-FIRST/DAY01/A001C001_260915_F1ST.mov": (7000, 55), "2026-09-FIRST/DAY01/notes.txt": (120, 55), "2026-09-FIRST/DAY02/B002C001_260916_F1ST.mov": (9000, 54),
         "2026-10-OLD/DAY01/A001C009_261101_R1AB.mov": (5000, 8), "2026-10-OLD/DAY01/audio/rec1.wav": (6000, 8), "2026-10-OLD/graphics/logo.png": (2_000_000, 7), "_exports/final-v1.mov": (12_000_000, 2)}
first = {"2026-09-FIRST/DAY01/A001C001_260915_F1ST.mov": (7000, 50), "2026-09-FIRST/DAY01/notes.txt": (120, 50)}
old = {"2026-10-OLD/DAY01/A001C009_261101_R1AB.mov": (5000, 20), "2026-10-OLD/DAY01/A001C010_261101_R1AB.mov": (4000, 20), "2026-10-OLD/DAY02/A001C011_261102_R1AB.mov": (6000, 19), "2026-10-OLD/notes.txt": (200, 19)}
drive("ARCH05", "card", 3, False, {"2026-11-EXAMPLE/CLIP1.mov": 3000, "2026-11-EXAMPLE/CLIP2.mov": 4000, "notes.txt": 200}, projects=[("2026-09-FIRST-FILM", first), ("2026-10-OLD-SPOT", old)])
drive("SONY-CARD-01", "card", 0, True, cam)
drive("EAGLE-SSD", "drive", 45, False, eagle)
print("seeded", len(ix.drives()), "drives, archives", len(ix.archives("U-ARCH05")))

# one real thumbnail for the first clip of each copied card (the page asks /api/thumb/<job>/<rel>)
def png(w, h, k):
    raw = b"".join(b"\x00" + b"".join(bytes(((40 + x * 150 // w) % 256, (60 + k * 40 + y * 100 // h) % 256, 160)) for x in range(w)) for y in range(h))
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


db = sqlite3.connect(os.path.join(root, "data", "dit.db"))
for k, (jid,) in enumerate(db.execute("SELECT id FROM job ORDER BY id").fetchall()):
    rel = db.execute("SELECT rel FROM clip WHERE job_id=? ORDER BY rel LIMIT 1", (jid,)).fetchone()[0]
    p = os.path.join(root, "thumbs", "j%d.png" % jid)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(png(160, 90, k))
    db.execute("UPDATE clip SET thumb=? WHERE job_id=? AND rel=?", (p, jid, rel))
db.commit(); db.close()
