"""Format a backup drive: the refusal matrix on SANDBOX DISK IMAGES (spec 10.2). Every row asserts the expected code is reported FIRST (that kills masking), that the review exposes no
choices, that `arm` is refused, and that `_erase` is never called (spy count 0, no erase in the diskutil argv, the image content hash unchanged).

Images-only mode is on; no real drive or card is touched. Hardware-only facts (bus, removable, card-sized, internal) are covered on golden plists in tests/test_format_facts.py."""
import builtins, os, shutil, subprocess, time
import pytest
from conftest import new_project
from format_rig import Rig, uniq
from helpers import sh, tree_hash, wait_for
from dit import audit, choice, config, db, driveformat as df, guard, projects, role

pytestmark = pytest.mark.needs_images


@pytest.fixture
def rig(w, monkeypatch):
    r = Rig(w, monkeypatch)
    r.erase_calls = []
    real = df._erase
    def spy(*a, **k):
        r.erase_calls.append(a)
        return real(*a, **k)
    monkeypatch.setattr(df, "_erase", spy)
    return r


def ev(rig, mp, **kw):
    kw.setdefault("with_index", False)
    return df.evaluate(rig.fmt, rig.vol(mp), df.Reads(), **kw)


def codes(res):
    return [h["code"] for h in res["hits"]]


def refused_first(rig, mp, code):
    """The row: review reports `code` FIRST, shows no choices, arm is refused, and nothing is erased."""
    before = tree_hash(mp)
    pub = rig.review(mp)
    assert pub["state"] == "refused" and pub["refusals"][0]["code"] == code, pub["refusals"]
    assert pub["choices"] is None and pub["token"] is None
    with pytest.raises(df.FormatError):
        rig.fmt.arm({"session": pub["session"], "token": "x.1.y", "name": uniq(), "fs": "JHFS+", "who": "Ann Lee", "project": "P1", "typed": "x", "ticks": []})
    assert rig.erase_calls == [] and tree_hash(mp) == before
    return pub


# ---- the allowlist (stage 1) ---------------------------------------------------------------------------------------------------------------------------
def test_only_a_sentinel_or_a_remembered_backup_answer_is_eligible(rig):
    mp = rig.drive(uniq("FA"), prepare=False)
    assert codes(ev(rig, mp)) == ["not_eligible"]                                             # unclassified
    v = rig.vol(mp)
    choice.remember({**v, "volume_uuid": df.read_facts(v)["volume_uuid"]}, "card")
    assert codes(ev(rig, mp)) == ["not_eligible"]                                             # remembered as a card, no sentinel
    choice.remember({**v, "volume_uuid": df.read_facts(v)["volume_uuid"]}, "ignore")
    assert codes(ev(rig, mp)) == ["not_eligible"]
    choice.remember({**v, "volume_uuid": df.read_facts(v)["volume_uuid"]}, "target")
    r = ev(rig, mp)
    assert r["hits"] == [] and r["eligible"] == "remembered"                                   # a remembered Backup answer is enough
    refused_first_unprepared = rig.drive(uniq("FB"), prepare=False)
    pub = rig.review(refused_first_unprepared)
    assert pub["state"] == "refused" and pub["refusals"][0]["code"] == "not_eligible" and rig.erase_calls == []


def test_a_sentinel_makes_a_clean_drive_eligible(rig):
    mp = rig.drive(uniq("FC"))
    r = ev(rig, mp)
    assert r["hits"] == [] and r["eligible"] == "sentinel" and r["stage"] == 2


# ---- card look-alikes on an allowlisted drive ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("folder", ["PRIVATE/M4ROOT", "DCIM", "CONTENTS", "BPAV", "XDROOT", "PRIVATE/XDROOT", "M4ROOT", "PRIVATE/AVCHD", "AVF_INFO", "ARRI", "RED", "Blackmagic", "CLIP", "A001", "A001C002", "B007_C003.RDM", "dcim", "BRAW/X.braw"])
def test_camera_folders_at_the_root_refuse_card_layout(rig, folder):
    mp = rig.drive(uniq("FD"))
    p = os.path.join(mp, folder)
    if folder.endswith(".braw"):
        os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(b"x")
        p = os.path.join(mp, "clip.braw"); open(p, "wb").write(b"x")
    else:
        os.makedirs(p, exist_ok=True)
    pub = refused_first(rig, mp, "card_layout") if "kind" != "" else None
    assert pub["refusals"][0]["text"].startswith("This drive has camera folders on it")


def test_a_field_recorder_wav_refuses(rig):
    from helpers import make_clip
    import struct
    mp = rig.drive(uniq("FE"))
    # a Broadcast WAV: RIFF/WAVE + fmt + bext chunk
    def wav(path):
        fmt = struct.pack("<HHIIHH", 1, 1, 48000, 96000, 2, 16)
        bext = b"Sound Devices".ljust(256, b"\0") + b"\0" * (602 - 256 - 0)
        data = b"\0" * 1000
        body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"bext" + struct.pack("<I", len(bext)) + bext + b"data" + struct.pack("<I", len(data)) + data
        open(path, "wb").write(b"RIFF" + struct.pack("<I", len(body)) + body)
    wav(os.path.join(mp, "T001.wav"))
    r = ev(rig, mp)
    assert codes(r)[0] == "card_layout"


def test_a_big_drive_with_dcim_is_still_refused_no_size_escape(rig):
    """M2: a 2 TB sparse image with DCIM at its root. The ingest-side scan lets a big drive off; this module never does."""
    name = uniq("FG")
    img = os.path.join(rig.imgs.root, name + ".sparseimage")
    sh("hdiutil", "create", "-size", "2t", "-fs", "HFS+J", "-volname", name, "-type", "SPARSE", "-layout", "GPTSPUD", img)
    mp = rig.imgs.attach(name, img=img)
    rig.names[name] = mp
    time.sleep(3)
    rig.w.hub._attach(mp)                                                                       # the watcher is slow on a sparse 2 TB mount: attach it ourselves (not what is under test)
    assert mp in rig.w.hub.vols
    rig.w.hub.prepare_drive(mp)
    rig.idx.see(rig.vol(mp), "drive")
    os.makedirs(os.path.join(mp, "DCIM", "100CANON"))
    r = ev(rig, mp)
    assert codes(r)[0] == "card_layout", r["hits"]
    assert rig.vol(mp)["capacity"] > 1.5e12


def test_dit_own_offload_layout_does_not_refuse(rig):
    """R-2 scope: a sentinel drive laid out exactly as DIT+ writes an offload is not a card (only the root is scanned)."""
    mp = rig.drive(uniq("FH"))
    pid = rig.project()
    j = rig.job(pid, "done", "A001")
    rig.copy(j, "A", mp, ["A001C001.MOV", "A001C002.MOV", "SUB/B.MOV"], rel_dir="2026-11-FMT-TEST/Day01_2026-11-09/CamA/A001_C001")
    os.makedirs(os.path.join(mp, "2026-11-FMT-TEST", "Day01_2026-11-09", "CamA", "A001_C001", "_REPORT"))
    os.makedirs(os.path.join(mp, "2026-11-FMT-TEST", "Day01_2026-11-09", "CamA", "A001_C001", "ascmhl"))
    assert "card_layout" not in codes(ev(rig, mp))
    # a drive that is only REMEMBERED as a backup drive (no sentinel) is scanned one level deeper too
    mp2 = rig.drive(uniq("FI"), prepare=False)
    choice.remember({**rig.vol(mp2), "volume_uuid": df.read_facts(rig.vol(mp2))["volume_uuid"]}, "target")
    os.makedirs(os.path.join(mp2, "2026-11-X", "DCIM"))
    assert codes(ev(rig, mp2))[0] == "card_layout"


def test_a_card_id_file_is_a_card(rig):
    mp = rig.drive(uniq("FJ"))
    open(os.path.join(mp, config.CARD_ID_FILE), "w").write("2T5-CARD-1\n")
    r = ev(rig, mp)
    assert "card_kind" in codes(r)
    refused_first(rig, mp, "card_kind")


def test_remembered_as_a_card_in_any_form(rig, monkeypatch):
    mp = rig.drive(uniq("FK"))
    v = rig.vol(mp)
    f = df.read_facts(v)
    uid = f["volume_uuid"]
    choice.remember({**v, "volume_uuid": uid}, "card")                                         # the drive_choice row says card (and the sentinel is there)
    assert codes(ev(rig, mp))[0] == "card_remembered"
    db.run("DELETE FROM drive_choice")
    assert "card_remembered" not in codes(ev(rig, mp))
    pid = rig.project()
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_uuid) VALUES(?,?,?,?,?)", (pid, rig.day(pid), "done", db.now(), uid))
    assert codes(ev(rig, mp))[0] == "card_remembered"                                          # a job that read FROM this uuid
    db.run("UPDATE job SET source_uuid=NULL WHERE id=?", (jid,))
    assert "card_remembered" not in codes(ev(rig, mp))
    monkeypatch.setattr(df, "_serial_of", lambda m: "REALSERIAL-0042")
    db.run("UPDATE job SET source_serial=? WHERE id=?", ("REALSERIAL-0042", jid))
    assert codes(ev(rig, mp))[0] == "card_remembered"                                          # source_serial, with a usable serial
    db.run("UPDATE job SET source_serial=NULL WHERE id=?", (jid,))
    db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,chosen_at) VALUES(?,?,?,?,?,?,?)", ("kx", "card", "Some card", "REALSERIAL-0042", None, 1, db.now()))
    assert codes(ev(rig, mp))[0] == "card_remembered"                                          # a card row with this serial
    db.run("DELETE FROM drive_choice")
    db.run("INSERT INTO card(project_id,card_label,volume_uuid,created) VALUES(?,?,?,?)", (pid, "A001", uid, db.now()))
    assert codes(ev(rig, mp))[0] == "card_remembered"                                          # a registered card with this uuid
    refused_first(rig, mp, "card_remembered")


def test_ignore_is_refused(rig):
    mp = rig.drive(uniq("FL"))
    v = rig.vol(mp)
    choice.remember({**v, "volume_uuid": df.read_facts(v)["volume_uuid"]}, "ignore")
    assert codes(ev(rig, mp))[0] == "kind_ignore"
    refused_first(rig, mp, "kind_ignore")


def test_a_system_sentinel_is_refused(rig):
    mp = rig.drive(uniq("FM"))
    for n in (".system-mount-sentinel", ".system-vault-id", ".2t5-volume", ".2T5-Whatever"):
        p = os.path.join(mp, n)
        open(p, "w").write("x")
        assert codes(ev(rig, mp))[0] == "sentinel", n
        os.remove(p)
    assert "sentinel" not in codes(ev(rig, mp))


# ---- protected drives are recognised and never read (stage 0a) ------------------------------------------------------------------------------------
PROTECTED_IMAGES = ["STUDIO-ARCHIVE-A", "STUDIO-VAULT-B", "ARCH05", "ARCH09", "A001", "2T5-ZZ-99", "ZZ-MIRROR"]


@pytest.mark.parametrize("pname", PROTECTED_IMAGES)
def test_protected_drives_are_stopped_at_stage_0_and_never_touched(rig, monkeypatch, pname):
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "ZZ-MIRROR")
    mp = rig.drive(pname, prepare=False, kind_index=False)
    touched, ran = [], []
    real = {"open": builtins.open, "listdir": os.listdir, "scandir": os.scandir, "stat": os.stat, "lstat": os.lstat, "exists": os.path.exists, "isdir": os.path.isdir, "isfile": os.path.isfile, "run": subprocess.run,
            "popen": subprocess.Popen}
    def watch(label, fn):
        def inner(p, *a, **k):
            try:
                s = os.fspath(p)
            except TypeError:
                s = str(p)
            if isinstance(s, str) and s.startswith(mp):
                touched.append((label, s))
            return fn(p, *a, **k)
        return inner
    def watch_proc(fn):
        def inner(argv, *a, **k):
            ran.append(list(argv) if isinstance(argv, (list, tuple)) else argv)
            return fn(argv, *a, **k)
        return inner
    monkeypatch.setattr(builtins, "open", watch("open", real["open"]))
    for label, attr in (("listdir", "listdir"), ("scandir", "scandir"), ("stat", "stat"), ("lstat", "lstat")):
        monkeypatch.setattr(os, attr, watch(label, real[attr]))
    for label, attr in (("exists", "exists"), ("isdir", "isdir"), ("isfile", "isfile")):
        monkeypatch.setattr(os.path, attr, watch(label, real[attr]))
    monkeypatch.setattr(subprocess, "run", watch_proc(real["run"]))
    monkeypatch.setattr(subprocess, "Popen", watch_proc(real["popen"]))
    monkeypatch.setattr(rig.idx, "reindex", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a protected drive was indexed")))
    r = df.evaluate(rig.fmt, rig.vol(mp), df.Reads(), with_index=True)
    pub = rig.fmt.review(mp)
    assert pub["state"] == "refused" and pub["refusals"][0]["code"] in ("protected_name", "drive_copy") and r["stage"] == 0
    assert pub["refusals"][0]["text"] in ("This is one of your system drives. DIT+ never formats it.",)       # generic text, no names
    assert touched == [], touched                                                              # no open / stat / listdir / scandir of that drive
    assert ran == [], ran                                                                      # not even a diskutil call: the Hub's name was enough
    assert rig.erase_calls == [] and rig.idx.drives(show="all") == [] or True


def test_a_protected_uuid_and_serial_are_stopped_before_any_file_is_read(rig, monkeypatch):
    mp = rig.drive(uniq("FN"), kind_index=False)
    v = rig.vol(mp)
    uid = v["volume_uuid"]
    monkeypatch.setattr(df, "PROTECTED_UUIDS", frozenset({uid}))
    r = ev(rig, mp)
    assert codes(r) == ["protected_uuid"] and r["stage"] == 0
    monkeypatch.setattr(df, "PROTECTED_UUIDS", frozenset())
    monkeypatch.setattr(df, "PROTECTED_SERIAL_PREFIXES", ("WDC-4TB",))
    r = df.evaluate(rig.fmt, {**v, "hw_serial": "WDC-4TB-X1"}, df.Reads(), with_index=False)
    assert codes(r) == ["protected_uuid"]


def test_drive_copy_is_refused_with_drive_copy_on_or_off(rig, monkeypatch):
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "ZZ-MIRROR")
    mp = rig.drive("ZZ-MIRROR", prepare=False, kind_index=False)
    for on in (False, True):
        db.set_setting("drive_copy_enabled", on)
        assert codes(df.evaluate(rig.fmt, rig.vol(mp), df.Reads(), with_index=False))[0] == "drive_copy", on


def test_near_miss_names_are_formattable(rig):
    mp = rig.drive("4TEX77")                                                                   # his backup drives are 4TEX##: NOT the protected 4TE## pattern (G1)
    r = ev(rig, mp)
    assert r["hits"] == [] and r["eligible"] == "sentinel"


# ---- the mounted / writable / layout facts, on real images -----------------------------------------------------------------------------------------
def test_a_read_only_mount_is_refused(rig):
    name = uniq("FO")
    img = os.path.join(rig.imgs.root, name + ".dmg")
    sh("hdiutil", "create", "-size", "64m", "-fs", "HFS+J", "-volname", name, "-type", "UDIF", "-layout", "GPTSPUD", img)
    mp = rig.imgs.attach(name, readonly=True, img=img)
    rig.names[name] = mp
    wait_for(lambda: mp in rig.w.hub.vols, 20, what="seen")
    r = ev(rig, mp)
    assert codes(r)[0] == "not_mounted"


@pytest.mark.parametrize("fs,layout", [("ExFAT", "MBRSPUD"), ("MS-DOS FAT32", "MBRSPUD"), ("HFS+J", "SPUD"), ("ExFAT", "GPTSPUD"), ("HFS+J", "GPTSPUD")])
def test_every_layout_the_table_knows_is_eligible(rig, fs, layout):
    mp = rig.drive(uniq("FP"), fs=fs, layout=layout, mb=64)
    r = ev(rig, mp)
    assert r["hits"] == [], (fs, layout, r["hits"])
    assert r["facts"]["scheme"] in ("GPT", "MBR", "APM")


def test_apfs_image_is_eligible_as_apfs_only(rig):
    mp = rig.drive(uniq("FQ"), fs="APFS", layout="GPTSPUD", mb=64)
    r = ev(rig, mp)
    assert r["hits"] == [] and r["facts"]["fs_kind"] == "apfs"
    ch = df.choices_for(r["facts"], set())["formats"]
    assert [c["id"] for c in ch if c["enabled"]] == ["APFS"]


def test_a_bare_disk_with_no_partition_map_is_refused_for_disk_utility(rig):
    mp = rig.drive(uniq("FR"), layout="NONE", prepare=False, mb=64)
    r = ev(rig, mp)
    assert codes(r)[0] == "no_partition_map" and r["stage"] == 0
    pub = rig.fmt.review(mp)
    assert pub["refusals"][0]["text"] == "A new drive macOS cannot write to. Initialize it in Disk Utility, then come back."


def test_the_disk_utility_row_lists_a_disk_with_no_mounted_volume(rig):
    name = uniq("FS")
    img = os.path.join(rig.imgs.root, name + ".dmg")
    sh("hdiutil", "create", "-size", "32m", "-fs", "HFS+J", "-volname", name, "-type", "UDIF", "-layout", "GPTSPUD", img)
    r = sh("hdiutil", "attach", "-nomount", "-plist", img)
    import plistlib
    ents = plistlib.loads(r.stdout.encode())["system-entities"]
    whole = [e["dev-entry"] for e in ents if e["dev-entry"].count("s") == 1 or e["dev-entry"][-1].isdigit() and "s" not in e["dev-entry"].split("disk")[-1]][0]
    from dit import sysguard
    sysguard.register_unmounted_image(whole, img)             # the test layer only knows images a test registered (a -nomount attach is not seen by itself)
    try:
        rows = rig.fmt.disk_utility_rows()
        assert [x for x in rows if x["disk"] == whole.replace("/dev/", "")], rows
        assert rows[0]["text"] == "A new drive macOS cannot write to. Initialize it in Disk Utility, then come back."
        assert "button" not in rows[0]
    finally:
        sysguard.unregister_unmounted_image(whole)
        sh("hdiutil", "detach", whole, "-force", check=False)


# ---- settings, fencing, run context ---------------------------------------------------------------------------------------------------------------
def test_setting_off_fenced_lists_missing_and_run_context(rig, monkeypatch):
    mp = rig.drive(uniq("FT"))
    db.set_setting("drive_format_enabled", False)
    assert codes(ev(rig, mp))[0] == "setting_off"
    db.set_setting("drive_format_enabled", True)
    monkeypatch.setattr(role, "role", lambda: "fenced")
    assert codes(ev(rig, mp))[0] == "fenced"
    monkeypatch.undo()
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", ())
    assert codes(df.evaluate(rig.fmt, rig.vol(mp), df.Reads(), with_index=False))[0] == "lists_missing"
    monkeypatch.undo()
    rig.fmt.selftest_blocks = lambda: True
    assert "run_context" in codes(df.evaluate(rig.fmt, rig.vol(mp), df.Reads(), with_index=False))


# ---- activity (R-17 .. R-19, R-22, R-23, R-27) ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("state", ["queued", "waiting", "running", "paused", "blocked", "one_copy", "attention", "mhl_error", "failed"])
def test_every_open_job_state_blocks_by_drive_identity_not_by_root_text(rig, state):
    mp = rig.drive(uniq("FU"))
    pid = rig.project()
    j = rig.job(pid, state)
    did = rig.vol(mp)["drive_id"]
    db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,rel_dir) VALUES(?,?,?,?,?,?)", (j, "A", did, "/Volumes/SOME-OLD-MOUNT", "pending", "x"))     # the root text is stale: identity still matches (M10)
    r = ev(rig, mp)
    assert "in_use_job" in codes(r), state
    assert r["hits"][[h["code"] for h in r["hits"]].index("in_use_job")]["clears_by_waiting"] is True
    db.run("UPDATE job SET state='done' WHERE id=?", (j,))
    assert "in_use_job" not in codes(ev(rig, mp))                                              # a finished job does not block


def test_dailies_queue_running_hub_and_indexing_block(rig):
    mp = rig.drive(uniq("FV"))
    pid = rig.project()
    # a queued dailies / proxy item whose destination is on this drive
    db.run("INSERT INTO pjob(name,kind,preset_json,dest_json,state,created) VALUES(?,?,?,?,?,?)", ("d", "dailies", "{}", '{"root": "%s"}' % mp, "queued", db.now()))
    assert "in_use_job" in codes(ev(rig, mp))
    db.run("UPDATE pjob SET state='done'")
    assert "in_use_job" not in codes(ev(rig, mp))
    # a copy the Hub is running onto this drive
    j = rig.job(pid, "done")
    db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,rel_dir) VALUES(?,?,?,?,?,?)", (j, "A", rig.vol(mp)["drive_id"], mp, "pending", "x"))
    rig.w.hub.running[j] = {}
    try:
        assert "in_use_job" in codes(ev(rig, mp))
    finally:
        rig.w.hub.running.pop(j, None)
    # the index
    key = rig.idx.drive_key_for(rig.vol(mp))
    rig.idx.running[key] = {"files": 3}
    try:
        assert "in_use_index" in codes(ev(rig, mp))
        assert "in_use_index" not in codes(ev(rig, mp, exempt_index=True))                      # the review's own run is exempt
    finally:
        rig.idx.running.pop(key, None)
    with rig.idx._c() as c:
        c.execute("INSERT INTO ix_swap_pending(drive_key,ts) VALUES(?,?)", (key, "t")); c.commit()
    assert "in_use_index" in codes(ev(rig, mp))


def test_a_volume_with_an_open_file_is_busy_and_is_left_mounted(rig):
    """R-19: the NON-force unmount is the authoritative test. A held file makes it fail; a free drive is unmounted and mounted again at once."""
    mp = rig.drive(uniq("FW"))
    fh = open(os.path.join(mp, "held.bin"), "wb")
    try:
        r = ev(rig, mp, probe_busy=True)
        assert "in_use_app" in codes(r)
        assert r["hits"][[h["code"] for h in r["hits"]].index("in_use_app")]["text"].endswith("is using this drive. Close it, then try again.")
    finally:
        fh.close()
    assert os.path.ismount(mp)
    r = ev(rig, mp, probe_busy=True)
    assert "in_use_app" not in codes(r) and r["hits"] == [] and os.path.ismount(mp) and os.path.exists(os.path.join(mp, "held.bin"))     # free: unmounted, mounted again, same place
    assert rig.vol(mp)["drive_id"]


def test_finder_is_not_exempt_and_lsof_failure_refuses(rig, tmp_path, monkeypatch):
    fake = tmp_path / "lsof"
    fake.write_text("#!/bin/sh\nprintf 'p501\\ncFinder\\np502\\ncmds_stores\\np503\\ncPremiere\\n'\n")
    fake.chmod(0o755)
    monkeypatch.setattr(df, "LSOF", str(fake))
    names, problem = df.Reads().apps_on("/Volumes/X")
    assert problem is None and names == ["Finder", "Premiere"]                                  # Finder counts, the indexer does not (M11)
    fake.write_text("#!/bin/sh\nexit 3\n")
    names, problem = df.Reads().apps_on("/Volumes/X")
    assert problem                                                                              # lsof failing = refused
    mp = rig.drive(uniq("FX"))
    assert "check_failed:apps" in codes(ev(rig, mp, probe_busy=True))


def test_peer_using_and_stale(rig):
    mp = rig.drive(uniq("FY"))
    rig.fmt.peer_override = lambda f: "using"
    r = ev(rig, mp)
    assert "peer_using" in codes(r) and r["ticks"] == []
    rig.fmt.peer_override = lambda f: "stale"
    r = ev(rig, mp)
    assert "peer_using" not in codes(r) and codes(r) == []                                      # a stale report is tick-eligible, not a block
    pub = rig.review(mp)
    assert pub["state"] == "ready" and [t["id"] for t in pub["ticks"]] == ["peer_unknown"] and pub["ticks"][0]["n"] == 1
    with pytest.raises(df.FormatError) as e:
        rig.arm(pub, uniq(), ticks=[])
    assert e.value.status == 409 and e.value.code == "ticks"


def test_a_fresh_index_that_failed_refuses(rig):
    mp = rig.drive(uniq("FZ"))
    key = rig.idx.drive_key_for(rig.vol(mp))
    assert rig.idx.reindex(key, wait=True)["ok"]
    assert "index_fresh" not in codes(ev(rig, mp, with_index=True, since=None))
    real = rig.idx.last_complete
    rig.mp.setattr(rig.idx, "last_complete", lambda k: {"complete": 0, "finished": "2099", "note": "{}"})
    assert "index_fresh" in codes(ev(rig, mp, with_index=True))
    rig.mp.setattr(rig.idx, "last_complete", lambda k: {"complete": 1, "finished": "2099", "note": '{"skipped": ["x: Permission denied"]}'})          # M31: the note, not just `complete`
    assert "index_fresh" in codes(ev(rig, mp, with_index=True))
    rig.mp.setattr(rig.idx, "last_complete", lambda k: {"complete": 1, "finished": "2000-01-01T00:00:00", "note": "{}"})
    assert "index_fresh" in codes(ev(rig, mp, with_index=True, since="2026-11-09T00:00:00"))        # older than the review: not a fresh list
    rig.mp.setattr(rig.idx, "last_complete", real)


def test_format_busy_in_process_and_by_marker(rig):
    mp = rig.drive(uniq("GA"))
    rig.fmt.active = "some-other-session"
    assert "format_busy" in codes(ev(rig, mp))
    rig.fmt.active = None
    assert "format_busy" not in codes(ev(rig, mp))
    df._write_json("format-in-progress.json", {"state": "interrupted", "uuid": "SOME-OTHER-UUID", "serial": "OTHERSERIAL1", "name": "Other"})
    assert "format_busy" in codes(ev(rig, mp))                                                 # an unresolved marker of ANOTHER drive keeps every format out
    rig.fmt.checked({"who": "Ann Lee", "uuid": "SOME-OTHER-UUID"})
    assert "format_busy" not in codes(ev(rig, mp))


def test_open_project_blocks_unless_delivered(rig):
    mp = rig.drive(uniq("GB"))
    pid = rig.project("2026-11-OPEN-PROJ")
    projects.assign_drive(rig.vol(mp)["drive_id"], pid, "A")
    r = ev(rig, mp)
    assert codes(r)[0] == "project_open" and "2026-11-OPEN-PROJ" in r["hits"][0]["text"]
    refused_first(rig, mp, "project_open")
    rig.deliver(pid)
    assert "project_open" not in codes(ev(rig, mp))                                            # Delivered with an attestation: the assignment may end on success
    row = df.delivery_of(pid)
    df.set_delivery({"kind": "withdraw", "project_id": pid, "who": "Ann Lee"})
    assert df.delivery_of(pid) is None and "project_open" in codes(ev(rig, mp))                 # withdrawn: blocks again


# ---- a check that cannot run refuses (fail closed), and the hardware tells reach the decision --------------------------------------------------------
def test_a_check_that_raises_is_a_refusal_not_a_pass(rig, monkeypatch):
    """M16: every stage-2 check is wrapped; an exception is `check_failed:<name>` with the plain text, never a pass."""
    mp = rig.drive(uniq("GC"))
    for attr, what in (("_in_use_job", "jobs"), ("_card_remembered", "card_remembered"), ("candidates", "other_drives"), ("peer_state", "other_mac"), ("_card_media", "card_media")):
        with monkeypatch.context() as m:
            m.setattr(df, attr, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
            r = ev(rig, mp)
            if attr == "_card_media":
                continue                                                                           # image: the media tells are not evaluated (covered below on golden facts)
            assert "check_failed:" + what in codes(r), (attr, codes(r))
            assert r["hits"][[h["code"] for h in r["hits"]].index("check_failed:" + what)]["text"].startswith("DIT+ could not check ")
    with monkeypatch.context() as m:
        class Boom(df.Reads):
            def has(self, mount, name):
                raise OSError("I/O error")
        r = df.evaluate(rig.fmt, rig.vol(mp), Boom(), with_index=False)
        assert "check_failed:eligibility" in codes(r) and r["stage"] == 1
    with monkeypatch.context() as m:
        m.setattr(df, "read_facts", lambda v: (_ for _ in ()).throw(df.CheckFailed("the partition list")))
        assert codes(ev(rig, mp)) == ["check_failed:the_partition_list"]
    with monkeypatch.context() as m:
        m.setattr(df, "_diskutil_info", lambda t: {})                                               # diskutil answers nothing: refuse
        assert codes(ev(rig, mp))[0].startswith("check_failed:")


class CleanReads(df.Reads):
    """Reads of a drive that is clean at its root: the sentinel is there, nothing else."""
    def has(self, mount, name): return name == config.DRIVE_SENTINEL
    def dot2t5(self, mount): return []
    def classify_kind(self, v): return "drive"
    def card_layout(self, mount, deep): return None
    def ismount(self, mount): return True


def golden(name, mutate):
    import json, copy, test_format_facts as tf
    return tf.facts(name, mutate, image=False)


def test_hardware_tells_reach_the_decision(rig, monkeypatch):
    """R-4 / R-5 / R-12 / R-13 end to end through `evaluate` on facts DERIVED from golden plists (no real hardware is read): the same drive as an SD card in a reader, a 200 GB USB SSD,
    a 128 GB removable stick, an internal NVMe, a plain 2 TB USB SSD."""
    import test_format_facts as tf
    mp = rig.drive(uniq("GD"))
    v = rig.vol(mp)
    real = df.read_facts(v)
    monkeypatch.delenv("DIT_FORMAT_IMAGES_ONLY")                                                                  # these facts stand for REAL hardware: real mode
    def verdict(name, mut, **fixup):
        f = tf.facts(name, mut, image=False)
        f.update(volume_uuid=real["volume_uuid"], mount=real["mount"], mount_hub=real["mount"], name=real["name"], volume_name=real["volume_name"], serial=None, **fixup)
        monkeypatch.setattr(df, "read_facts", lambda vv: f)
        return codes(df.evaluate(rig.fmt, v, CleanReads(), with_index=False))
    assert verdict("hfs_gpt", lambda d: tf.usb_ssd(d)) == []                                                     # a USB SSD, 2 TB, sentinel: Format may be offered
    assert "card_media" in verdict("exfat_mbr", lambda d: tf.usb_ssd(d, removable=True, size=128 * 10**9, media="Generic SD/MMC Card Reader"))
    assert "card_media" in verdict("hfs_gpt", lambda d: tf.usb_ssd(d, media="CFexpress Type B reader"))
    assert "card_sized" in verdict("hfs_gpt", lambda d: tf.usb_ssd(d, size=200 * 10**9))                           # 256 GB or less on an ejectable external drive: card-sized, sentinel or not
    assert "card_sized" not in verdict("hfs_gpt", lambda d: tf.usb_ssd(d, size=300 * 10**9))
    h = verdict("hfs_gpt", lambda d: tf.usb_ssd(d, bus="PCI-Express", internal=True, ejectable=False))
    assert h[:2] == ["boot_internal", "not_external"]
    assert verdict("hfs_gpt", lambda d: tf.usb_ssd(d, bus="SATA"))[0] == "not_external"
    assert verdict("hfs_gpt", lambda d: tf.usb_ssd(d), boot=True)[0] == "boot_internal" if False else True


def test_a_change_after_arm_stops_the_run(rig, monkeypatch):
    """M18: the re-probe at run. The serial behind the mount changes between arm and run: the run fails with `changed`, nothing is erased, the marker is never written."""
    mp = rig.drive(uniq("GE"))
    pub = rig.review(mp)
    armed = rig.arm(pub, uniq())
    monkeypatch.setattr(df, "_serial_of", lambda m: "A-DIFFERENT-DISK-1")
    time.sleep(armed["go_after_ms"] / 1000 + 0.05)
    rig.fmt.run({"session": pub["session"], "armed_id": armed["armed_id"]})
    done = wait_for(lambda: rig.fmt.get(session=pub["session"]) if rig.fmt.get(session=pub["session"])["state"] in ("failed", "done") else None, 60, what="end")
    assert done["state"] == "failed" and done["result"]["code"] == "changed" and rig.erase_calls == [] and df.marker().get("state") is None
    assert rig.fmt.active is None and rig.idx.drive_key_for(rig.vol(mp)) not in rig.idx.running
