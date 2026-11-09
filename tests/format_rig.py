"""The rig of the "Format a backup drive" tests: sandbox DISK IMAGES only (tests/helpers.py Imgs), images-only mode on. Nothing here touches a real drive or a real card.

A Rig sits on the conftest `w` world (a Hub on a private mount root, a database, a state folder). It makes backup drives (an image, a layout, a file system, the DIT+ sentinel), puts
files and a ledger on them, and drives the Controller the way the page does: review -> arm -> countdown -> run."""
import json, os, plistlib, re, secrets, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401
from helpers import sh, wait_for, SANDBOX
from dit import audit, config, db, diskindex, driveformat, guard, volumes

FIXED_MTIME_NS = 1_700_000_000 * 10**9


def uniq(prefix="ZT"):
    """A volume name no real drive and no other test run uses (a formatted image mounts under /Volumes for a moment)."""
    return prefix + secrets.token_hex(3).upper()


class Rig:
    def __init__(self, w, monkeypatch, countdown=0.3):
        self.w = w
        monkeypatch.setenv("DIT_FORMAT_IMAGES_ONLY", "1")
        monkeypatch.setenv("DIT_FORMAT_SANDBOX_ROOT", SANDBOX)
        monkeypatch.setenv("DIT_FORMAT_SELFTEST", "0")
        monkeypatch.setattr(driveformat, "_boot_disks", lambda: {"disk0", "disk1", "disk2", "disk3"})
        monkeypatch.setattr(driveformat, "_serial_of", lambda m: None)
        monkeypatch.setattr(driveformat, "COUNTDOWN_FLOOR_S", countdown)
        db.set_setting("format_countdown_s", countdown)
        self.mp = monkeypatch
        w.hub._stop.set()                                  # the Hub house thread writes reports onto drives that hold jobs: a report written between the review and the run is a safe archive_failed (Try again); the tests keep it quiet
        self.idx = diskindex.DiskIndex(os.path.join(w.root, "idx", "index.db"))
        w.hub.indexer = self.idx
        self.fmt = driveformat.Controller(w.hub, self.idx)
        self.fmt.peer_override = lambda f: "none"
        self.imgs = w.imgs
        self.names = {}

    # ---- drives ---------------------------------------------------------------------------------------------------------------------------------
    def drive(self, name, fs="HFS+J", layout="GPTSPUD", mb=96, prepare=True, fill=None, kind_index=True):
        img = os.path.join(self.imgs.root, name + ".dmg")
        sh("hdiutil", "create", "-size", "%dm" % mb, "-fs", fs, "-volname", name, "-type", "UDIF", "-layout", layout, img)
        mp = self.imgs.attach(name, img=img)
        wait_for(lambda: mp in self.w.hub.vols, 120, what="drive seen")
        if fill:
            fill(mp)
        if prepare:
            self.w.hub.prepare_drive(mp)
            wait_for(lambda: self.w.hub.vols[mp].get("kind") == "drive", 60, what="drive kind")
        if kind_index:
            self.idx.see(self.w.hub.vols[mp], self.w.hub.vols[mp].get("kind") or "drive")
        self.names[name] = mp
        return mp

    def vol(self, mp):
        return self.w.hub.vols[mp]

    def put(self, mp, rel, size=1000, mtime_ns=FIXED_MTIME_NS, fill=b"x"):
        p = os.path.join(mp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write((fill * size)[:size])
        os.utime(p, ns=(mtime_ns, mtime_ns))
        return p

    def tree_listing(self, mp):
        out = {}
        for r, ds, fs in os.walk(mp):
            for f in fs:
                p = os.path.join(r, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if not os.path.relpath(p, mp).startswith((".fseventsd", ".Spotlight", ".Trashes", ".TemporaryItems", ".DocumentRevisions")):
                    out[os.path.relpath(p, mp)] = (st.st_size, st.st_mtime_ns)
        return out

    def device_of(self, mp):
        return self.imgs.attached[[n for n, m in self.names.items() if m == mp][0]][0].replace("/dev/", "")

    # ---- the ledger ---------------------------------------------------------------------------------------------------------------------------
    def project(self, name="2026-11-FMT-TEST"):
        from dit import projects
        pid = projects.create_project(name, "TEST")
        projects.set_active(pid)
        return pid

    def day(self, pid):
        r = db.one("SELECT id FROM shoot_day WHERE project_id=?", (pid,))
        if r:
            return r["id"]
        return db.run("INSERT INTO shoot_day(project_id,n,date,status) VALUES(?,?,?,?)", (pid, 1, "2026-11-09", "open"))

    def job(self, pid, state="done", label="A001"):
        return db.run("INSERT INTO job(project_id,day_id,state,created,card_label) VALUES(?,?,?,?,?)", (pid, self.day(pid), state, db.now(), label))

    def copy(self, jid, role, mp, rels, rel_dir="Day01/CamA/A001", size=1000, state="verified", put=True, mtime_ns=FIXED_MTIME_NS, dstate="complete"):
        """A ledger copy of job `jid` as role `role` on the drive mounted at mp; with put=True the files really exist there (sizes and times as the ledger says)."""
        did = self.vol(mp)["drive_id"]
        db.run("INSERT OR REPLACE INTO job_dest(job_id,role,drive_id,root,state,rel_dir) VALUES(?,?,?,?,?,?)", (jid, role, did, mp, dstate, rel_dir))
        for rel in rels:
            if not db.one("SELECT 1 FROM job_file WHERE job_id=? AND rel=?", (jid, rel)):
                db.run("INSERT INTO job_file(job_id,rel,size,mtime_ns,state) VALUES(?,?,?,?,?)", (jid, rel, size, mtime_ns, "verified"))
            db.run("INSERT OR REPLACE INTO job_file_dest(job_id,rel,role,state,hash) VALUES(?,?,?,?,?)", (jid, rel, role, state, "h"))
            if put:
                self.put(mp, rel_dir + "/" + rel, size, mtime_ns)
        return did

    def deliver(self, pid, who="Test Person", ref="LT-0412"):
        return driveformat.set_delivery({"kind": "set", "project_id": pid, "state": "delivered", "where_kind": "lto", "ref": ref, "who": who})

    # ---- the page's steps ---------------------------------------------------------------------------------------------------------------------
    def review(self, mp, timeout=60):
        pub = self.fmt.review(mp, origin="http://127.0.0.1")
        if pub["state"] in ("refused",):
            return pub
        sid = pub["session"]
        wait_for(lambda: self.fmt.get(session=sid)["state"] not in ("checking", "indexing"), timeout, what="review")
        return self.fmt.get(session=sid)

    def arm(self, pub, name, fs="JHFS+", who="Tester Ann", project="2026-11-FMT-TEST", typed=None, ticks=None, token=None):
        ticks = [t["id"] for t in pub["ticks"]] if ticks is None else ticks
        return self.fmt.arm({"session": pub["session"], "token": token or pub["token"], "name": name, "fs": fs, "who": who, "project": project,
                             "typed": pub["review"]["header"]["name"] if typed is None else typed, "ticks": ticks})

    def go(self, pub, armed, timeout=120):
        """Wait out the countdown, run, and wait for the end."""
        time.sleep(armed["go_after_ms"] / 1000.0 + 0.05)
        self.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]})
        return wait_for(lambda: self.fmt.get(session=pub["session"]) if self.fmt.get(session=pub["session"])["state"] in ("done", "failed", "unknown") else None, timeout, what="format end")

    def format(self, mp, new_name=None, fs="JHFS+", **kw):
        pub = self.review(mp)
        assert pub["state"] == "ready", pub
        new_name = new_name or uniq()
        armed = self.arm(pub, new_name, fs, **kw)
        return pub, self.go(pub, armed), new_name

    def audit_actions(self):
        out = []
        try:
            for ln in open(audit._path()):
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
        except OSError:
            pass
        return out
