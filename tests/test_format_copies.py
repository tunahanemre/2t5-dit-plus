"""Format a backup drive: "Keep 2 copies" (the maintainer, 2026-11-09 decision a), on SANDBOX DISK IMAGES. A drive may be formatted only while at least 2 verified copies of every clip stay on 2 OTHER
physical drives, each proven by that drive's CURRENT index while it is plugged in, or while the project is marked Delivered/Archived with an attestation. An offline drive, the Drive copy,
a protected drive, a card, an erased/skipped/pending copy and a second copy on the same physical disk never count."""
import os, time
import pytest
from conftest import new_project
from format_rig import Rig, uniq, FIXED_MTIME_NS
from helpers import wait_for
from dit import choice, db, driveformat as df, guard, projects

pytestmark = pytest.mark.needs_images
FILES = ["a.mov", "b.mov"]
REL_DIR = "Day01/CamA/A001"


@pytest.fixture
def rig(w, monkeypatch):
    r = Rig(w, monkeypatch)
    r.erase_calls = []
    real = df._erase
    monkeypatch.setattr(df, "_erase", lambda *a, **k: (r.erase_calls.append(a), real(*a, **k))[1])
    return r


class Trio:
    def __init__(self, rig, y=True, z=True, delivered=False):
        self.rig = rig
        self.pid = rig.project("2026-11-COPIES")
        self.x = rig.drive(uniq("KX"))
        self.y = rig.drive(uniq("KY"))
        self.z = rig.drive(uniq("KZ"))
        self.j = rig.job(self.pid)
        rig.copy(self.j, "A", self.x, FILES)
        if y:
            rig.copy(self.j, "B", self.y, FILES)
        if z:
            for rel in FILES:
                rig.put(self.z, REL_DIR + "/" + rel, 1000, FIXED_MTIME_NS)                          # a third copy with no ledger row: proven by the index alone
        if delivered:
            rig.deliver(self.pid)

    def review(self):
        return self.rig.review(self.x)


def short(pub):
    return pub["refusals"][0]["code"], pub["refusals"][0]["text"]


def test_exactly_two_copies_on_two_other_drives_passes(rig):
    t = Trio(rig)
    pub = t.review()
    assert pub["state"] == "ready", pub["refusals"]
    assert pub["review"]["verdict"] == {"ok": True, "text": "Can be formatted: every clip keeps 2 copies."}
    oc = {(c["drive"], c["plugged_in"], c["counted"]) for c in pub["review"]["other_copies"] if c["job"] == t.j}
    assert (df.nfc(rig.vol(t.y)["name"]), True, True) in oc
    assert pub["review"]["other_copies"][0]["text"].endswith("Plugged in. Checked just now.")


def test_one_copy_is_not_enough(rig):
    t = Trio(rig, z=False)
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two" and short(pub)[1].startswith("2 clips would have fewer than 2 copies.")
    assert pub["review"]["short"][0]["copies"] == 1 and pub["review"]["verdict"]["ok"] is False and pub["choices"] is None
    assert rig.erase_calls == []


def test_two_copies_on_the_same_physical_disk_are_one(rig, monkeypatch):
    t = Trio(rig, z=False)
    real = df.candidates
    def same_disk(ctx, f):
        cs = real(ctx, f)
        for c in cs:
            c["whole"] = "disk999"                                                                    # Y and Z claim the same physical disk
        return cs
    for rel in FILES:
        rig.put(t.z, REL_DIR + "/" + rel, 1000, FIXED_MTIME_NS)
    assert t.review()["state"] == "ready"
    monkeypatch.setattr(df, "candidates", same_disk)
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two"


def test_an_unplugged_copy_does_not_count(rig):
    t = Trio(rig)
    assert t.review()["state"] == "ready"
    name_y = [n for n, m in rig.names.items() if m == t.y][0]
    rig.imgs.detach(name_y)
    wait_for(lambda: t.y not in rig.w.hub.vols, 20, what="y gone")
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two"


@pytest.mark.parametrize("state", ["skipped", "pending", "failed"])
def test_a_ledger_copy_that_is_not_verified_does_not_count(rig, state):
    t = Trio(rig)
    db.run("UPDATE job_file_dest SET state=? WHERE job_id=? AND role='B'", (state, t.j))
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two"                                   # Y holds the files, the ledger does not call them verified; Z alone is 1


def test_an_erased_copy_never_counts_again(rig):
    t = Trio(rig)
    assert t.review()["state"] == "ready"
    db.run("INSERT INTO copy_erased(job_id,role,reason,ts,ts_utc) VALUES(?,?,?,?,?)", (t.j, "B", "formatted", db.now(), "2026-11-09T00:00:00Z"))
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two"


def test_a_copy_whose_index_no_longer_holds_the_file_does_not_count(rig):
    t = Trio(rig)
    os.remove(os.path.join(t.y, REL_DIR, "b.mov"))                                                    # b.mov is gone from Y: the fresh review index sees it
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two" and short(pub)[1].startswith("1 clips would")
    assert pub["review"]["short"][0]["rel"] == "b.mov"


def test_same_name_and_size_with_another_modified_time_is_not_a_copy(rig):
    t = Trio(rig)
    os.utime(os.path.join(t.y, REL_DIR, "a.mov"), ns=(FIXED_MTIME_NS + 50 * 10**9, FIXED_MTIME_NS + 50 * 10**9))
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two"


def test_the_drive_copy_and_a_protected_drive_never_count(rig, monkeypatch):
    """A copy only on the Drive copy (D) or on a protected drive is no copy (those drives are never read, so nothing can prove it)."""
    monkeypatch.setattr(config_mod(), "DRIVE_COPY_VOLUME", "ZZ-MIRROR")
    t = Trio(rig, z=False)
    d = rig.drive("ZZ-MIRROR", prepare=False, kind_index=False)
    p = rig.drive("ARCH09", prepare=False, kind_index=False)
    for m in (d, p):
        rig.w.hub.vols[m]["kind"] = "drive"                                                          # as if the Hub had taken them for backup drives: the filter in `candidates` is what keeps them out
    for m in (d, p):
        for rel in FILES:
            rig.put(m, REL_DIR + "/" + rel, 1000, FIXED_MTIME_NS)
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two"
    assert pub["review"]["short"][0]["copies"] == 1


def config_mod():
    from dit import config
    return config


def test_delivered_with_an_attestation_passes_without_other_copies_and_withdrawn_refuses(rig):
    t = Trio(rig, y=False, z=False, delivered=True)
    pub = t.review()
    assert pub["state"] == "ready", pub["refusals"]
    line = "DIT+ cannot check this copy. Delivered %s. LTO tape ID LT-0412. Entered by Test Person on %s." % (time.strftime("%Y-%m-%d"), time.strftime("%Y-%m-%d"))
    assert pub["review"]["projects"][0]["delivery"] == line and pub["review"]["delivery_notes"][0]["line"] == line
    df.set_delivery({"kind": "withdraw", "project_id": t.pid, "who": "Ann Lee"})
    pub = t.review()
    assert pub["state"] == "refused" and short(pub)[0] == "keep_two"
    rig.deliver(t.pid, ref="cloud:bucket/x")                                                         # set again: the newest non-withdrawn note counts
    assert t.review()["state"] == "ready"


def test_delivery_validation_and_append_only(rig):
    pid = rig.project("2026-11-DELIV")
    base = {"kind": "set", "project_id": pid, "state": "archived", "where_kind": "cloud", "ref": "gs://bucket/folder", "who": "Ann Lee"}
    row = df.set_delivery(base)
    assert row["state"] == "archived" and row["where_kind"] == "cloud" and row["on_date"] == time.strftime("%Y-%m-%d") and row["ts_utc"].endswith("Z")
    for bad in ({"ref": "ab"}, {"ref": "x" * 201}, {"who": "A"}, {"who": "x" * 61}, {"state": "gone"}, {"where_kind": "pigeon"}, {"on_date": "yesterday"}, {"project_id": 999999}, {"kind": "zap"}):
        with pytest.raises(ValueError):
            df.set_delivery({**base, **bad})
    with pytest.raises(Exception):
        db.run("UPDATE project_delivery SET who='x'")
    with pytest.raises(Exception):
        db.run("DELETE FROM project_delivery")
    with pytest.raises(ValueError):
        df.set_delivery({"kind": "withdraw", "project_id": rig.project("2026-11-NONE"), "who": "Ann Lee"})


def test_files_dit_does_not_know_need_a_tick(rig):
    t = Trio(rig)
    rig.put(t.x, "Loose/footage.mov", 4000)                                                           # on the drive, under no offload folder DIT+ wrote there
    pub = t.review()
    assert pub["state"] == "ready" and [x["id"] for x in pub["ticks"]] == ["unknown_files"] and pub["ticks"][0]["n"] == 2
    assert pub["ticks"][0]["text"] == "1 file here (4.00 KB) has no backup in DIT+. I know it will be gone."
    assert pub["review"]["unknown"]["files"] == 1 and pub["review"]["unknown"]["samples"] == ["Loose/footage.mov"]                      # DIT+'s own drive marker is not footage
    with pytest.raises(df.FormatError) as e:
        rig.arm(pub, uniq(), ticks=[])
    assert e.value.status == 409 and e.value.code == "ticks"
    armed = rig.arm(pub, uniq(), ticks=["unknown_files"])
    assert armed["state"] == "armed"
    rig.fmt.cancel({"session": pub["session"]})


def test_ending_assignments_are_listed_in_the_review(rig):
    t = Trio(rig, delivered=True)
    projects.assign_drive(rig.vol(t.x)["drive_id"], t.pid, "A")
    pub = t.review()
    assert pub["state"] == "ready"
    assert pub["review"]["ending"] == [{"project": "2026-11-COPIES", "role": "A", "text": "It will stop being Copy A for 2026-11-COPIES."}]


def test_a_drive_with_no_files_has_nothing_to_save(rig):
    """The 0-file path: a remembered backup drive with nothing on it. `archive_for_format` returns None; the run says so and does not fail."""
    name = uniq("KE")
    mp = rig.drive(name, prepare=False)
    choice.remember({**rig.vol(mp), "volume_uuid": df.read_facts(rig.vol(mp))["volume_uuid"]}, "target")
    rig.idx.see(rig.vol(mp), "drive")
    pub, done, new = rig.format(mp, project="")
    assert done["state"] == "done" and done["result"]["saved_list"] is None and done["result"]["list_text"] == "Nothing to save: the drive was empty."


# ---- the Format UI builder's four requests (2026-11-09) ----------------------------------------------------------------------------------------------
def test_review_projects_carry_project_id_and_choices_carry_guess_and_taken_names(rig):
    t = Trio(rig, y=False, z=False, delivered=True)
    pub = t.review()
    assert pub["state"] == "ready"
    assert [p["project_id"] for p in pub["review"]["projects"]] == [t.pid] and pub["review"]["offloads"][0]["project_id"] == t.pid
    assert pub["choices"]["project_guess"] == "2026-11-COPIES"                                        # from the job_dest rows on this drive
    taken = pub["choices"]["taken_names"]
    own = df.nfc(rig.vol(t.x)["name"]).casefold()
    assert own not in taken and df.nfc(rig.vol(t.y)["name"]).casefold() in taken and df.nfc(rig.vol(t.z)["name"]).casefold() in taken
    assert taken == sorted(taken)


def test_project_guess_falls_back_to_the_assignment(rig):
    mp = rig.drive(uniq("KG"))
    pid = rig.project("2026-11-ASSIGNED")
    rig.deliver(pid)
    projects.assign_drive(rig.vol(mp)["drive_id"], pid, "B")
    assert df.project_guess(rig.fmt, df.read_facts(rig.vol(mp))) == "2026-11-ASSIGNED"
    mp2 = rig.drive(uniq("KH"))
    assert df.project_guess(rig.fmt, df.read_facts(rig.vol(mp2))) is None


def test_sentinel_and_housekeeping_are_not_unknown_files(rig):
    mp = rig.drive(uniq("KI"))
    rig.put(mp, "Loose/real.mov", 10)
    class Idx:
        @staticmethod
        def current_files(key):
            return [(".2t5-dit-drive", ".2t5-dit-drive", 20, 1), (".DS_Store", ".DS_Store", 5, 1), ("._x", "._x", 5, 1), (".Trashes/501/a", "a", 5, 1), (".fseventsd/uuid", "uuid", 5, 1),
                    ("Loose/real.mov", "real.mov", 10, 1), ("Loose/.DS_Store", ".DS_Store", 5, 1)]
    class Ctx:
        idx = Idx
    n, nb, samples = df.unknown_files(Ctx, df.read_facts(rig.vol(mp)), "k")
    assert samples == ["Loose/real.mov"] and n == 1
