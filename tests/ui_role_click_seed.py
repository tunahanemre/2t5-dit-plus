"""Seeds a PRIVATE database (DIT_DATA) for tests/ui_role_click.py: four sandbox drives, each indexed AND remembered with a role (plain folders stand in for drives, no real volume).
usage: DIT_DATA=<private data dir> python tests/ui_role_click_seed.py <scratch dir for the fake mounts>"""
import os, sys, threading
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dit import config, db, diskindex, choice

db._path = None; db._local = threading.local(); db.init(os.path.join(config.DATA, "dit.db"))
scratch = sys.argv[1]
ix = diskindex.DiskIndex()
for name, kind, role, attached in (("SONY-CARD-01", "card", "card", True), ("EAGLE-SSD", "drive", "target", True), ("ZZZ-STUDIO-VAULT-B", "drive", "target", False), ("ZZZ-LATER-C", "drive", "ignore", False)):
    m = os.path.join(scratch, name)
    os.makedirs(m, exist_ok=True); open(os.path.join(m, "x.mov"), "wb").write(b"x" * 100)
    v = {"name": name, "mount": m, "hw_serial": None, "volume_uuid": "U-" + name, "capacity": 2 * 10 ** 12}
    key = ix.see(v, kind)
    assert ix.reindex(key, wait=True)["ok"]
    choice.remember({"name": name, "volume_uuid": "U-" + name, "capacity": 2 * 10 ** 12, "fs": "exFAT"}, role)
    import sqlite3
    c = sqlite3.connect(ix.path); c.execute("UPDATE ix_drive SET attached=? WHERE key=?", (1 if attached else 0, key)); c.commit(); c.close()
print("seeded", len(ix.drives()))
