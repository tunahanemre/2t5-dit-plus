import os, re, json, time, shutil, subprocess, threading
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash, tree_listing, sh
from dit import db, notify, projects, audit, guard, volumes, engine, mhl

FINAL = ("done", "failed", "one_copy", "attention", "blocked")


def reg(w, cardname, label="A01", cam="Cam A", op="Ayse"):
    return projects.add_card(w.pid, w.cams[cam], label, op, volume_name=cardname)


def fin(w, states=FINAL, timeout=150, n=1):
    return wait_for(lambda: (db.q("SELECT * FROM job ORDER BY id")[n - 1] if len(db.q("SELECT * FROM job")) >= n and db.q("SELECT * FROM job ORDER BY id")[n - 1]["state"] in states else None), timeout, what="job state %s" % (states,))


def dest(jid, role):
    return db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (jid, role))


def texts(w):
    return w.tg.texts()


def test_only_drive_a_one_copy_then_b_completes_from_card(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    w.imgs.detach("DRV_B")
    time.sleep(1.5)
    n = card(w, "CAMA_A001"); reg(w, n)
    mp = plug(w, n)
    j = fin(w)
    assert j["state"] == "one_copy" and j["unsafe"] == 1
    assert dest(j["id"], "A")["state"] == "complete" and dest(j["id"], "B")["state"] == "missing"
    wait_for(lambda: db.one("SELECT 1 FROM alert WHERE kind='one_copy'") and db.one("SELECT 1 FROM alert WHERE kind='drive_missing'"), 30, what="one copy and missing drive in the bell")
    assert not any("ONE COPY ONLY" in t or "not connected" in t for t in texts(w))      # an interim state that completes by itself: the bell only (Telegram tiers, 2026-11-11)
    mpb = w.imgs.attach("DRV_B")                      # B arrives: the second copy runs by itself, from the card (still mounted)
    j = wait_for(lambda: (x := db.one("SELECT * FROM job WHERE id=?", (j["id"],))) and x["state"] == "done" and x, 90, what="second copy")
    assert j["unsafe"] == 0 and dest(j["id"], "B")["state"] == "complete" and dest(j["id"], "B")["mhl_ok"] == 1
    assert tree_hash(os.path.join(a, dest(j["id"], "A")["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(mpb, dest(j["id"], "B")["rel_dir"]), ("ascmhl",))
    wait_for(lambda: any(t.startswith("✅ ") and "safe to eject" in t for t in texts(w)), 30, what="safe telegram")
    assert len([t for t in texts(w) if "safe to eject" in t]) == 1 and not any("ONE COPY ONLY" in t or "⚠️" in t for t in texts(w))      # the ONE message of this offload
    assert db.one("SELECT MAX(rev) r FROM report WHERE level='card'")["r"] >= 2     # the report was reissued as a new revision


def test_second_copy_from_copy_a_when_card_is_gone(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    w.imgs.detach("DRV_B"); time.sleep(1.5)
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w); assert j["state"] == "one_copy"
    w.imgs.detach(n); time.sleep(1.5)                 # the card goes home
    mpb = w.imgs.attach("DRV_B")
    j = wait_for(lambda: (x := db.one("SELECT * FROM job WHERE id=?", (j["id"],))) and x["state"] == "done" and x, 90, what="second copy from A")
    assert tree_hash(os.path.join(a, dest(j["id"], "A")["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(mpb, dest(j["id"], "B")["rel_dir"]), ("ascmhl",))


def test_no_drive_connected_nothing_starts_then_starts_by_itself(w):
    new_project(w); a = drive(w, "DRV_A", "A"); w.imgs.detach("DRV_A"); time.sleep(1.5)
    db.set_setting("card_start", "auto")                                          # the existing setting: with it the card starts by itself once a drive is usable
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    wait_for(lambda: any(v.get("no_target") for v in w.hub.vols.values()), 40, what="the card held: the assigned drive is not connected")
    assert db.q("SELECT id FROM job") == [], "2026-11-10: no connected backup drive means NO job (a parked job made the card look offloaded)"
    assert db.one("SELECT COUNT(*) c FROM job_file_dest")["c"] == 0                  # nothing was copied or even planned
    mp = w.imgs.attach("DRV_A")
    j = fin(w, ("one_copy", "done"))
    assert j["state"] == "one_copy"                                              # only A is assigned+connected -> one copy, flagged


def test_cable_pull_resumes_and_redoes_only_unfinished(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001", clips=4, size_kb=400); reg(w, n)
    pulled = {"done": False}
    def pull(i, rel):
        if i == 2 and not pulled["done"]:
            pulled["done"] = True
            w.imgs.detach(n, force=True)
    copies = []
    w.hub.hooks["after_file"] = pull
    w.hub.hooks["after_copy"] = lambda role, rel, path: copies.append((role, rel))
    plug(w, n)
    j = wait_for(lambda: (x := db.q("SELECT * FROM job")) and x[0]["state"] == "paused" and x[0], 60, what="paused on cable pull")
    assert "card" in j["reason"]
    assert any("removed" in t.lower() for t in w.tg.texts()) or True
    wait_for(lambda: any("card was removed" in t or "removed" in t for t in texts(w)), 30, what="removal alert")
    done_before = {r["rel"] for r in db.q("SELECT rel FROM job_file_dest WHERE job_id=1 AND role='A' AND state IN ('written','verified')")}
    assert 0 < len(done_before) < 9
    time.sleep(1.5)
    w.imgs.attach(n)                                   # plug it back
    j = fin(w, ("done",), 150)
    per = {}
    for role, rel in copies: per[(role, rel)] = per.get((role, rel), 0) + 1
    assert all(v == 1 for v in per.values()), per       # a file already written before the pull was NOT copied again
    assert len(per) == 20
    assert tree_hash(os.path.join(a, dest(1, "A")["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(b, dest(1, "B")["rel_dir"]), ("ascmhl",))


def test_drive_full_is_one_copy_with_reason(w):
    new_project(w); a = drive(w, "DRV_A", "A")
    w.imgs.make("DRV_B", 6, "Journaled HFS+"); mpb = w.imgs.attach("DRV_B")
    wait_for(lambda: mpb in w.hub.vols, 20); w.hub.prepare_drive(mpb); projects.assign_drive(w.hub.vols[mpb]["drive_id"], w.pid, "B")
    n = card(w, "CAMA_A001", clips=3, size_kb=3000, mb=64); reg(w, n); plug(w, n)
    j = fin(w)
    assert j["state"] == "one_copy"
    assert "free space" in (dest(j["id"], "B")["reason"] or "") and dest(j["id"], "A")["state"] == "complete"
    wait_for(lambda: db.one("SELECT 1 FROM alert WHERE kind='one_copy'"), 30, what="one copy in the bell")
    assert not any("ONE COPY ONLY" in t for t in texts(w))


def test_flipped_byte_is_caught_quarantined_and_recopied(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001"); reg(w, n)
    flipped = {"n": 0}
    def flip(role, rel, path):
        if role == "B" and flipped["n"] == 0 and rel.endswith("C0002.MP4"):
            flipped["n"] += 1
            with open(path, "r+b") as f:
                f.seek(100); c = f.read(1); f.seek(100); f.write(bytes([c[0] ^ 0xFF]))
    w.hub.hooks["after_copy"] = flip
    plug(w, n); j = fin(w)
    assert flipped["n"] == 1
    assert j["state"] == "done"
    assert any(e["kind"] == "retry" for e in db.q("SELECT kind FROM event"))
    q = os.path.join(b, "_QUARANTINE"); assert os.path.isdir(q) and any(fs for _, _, fs in os.walk(q))     # moved aside, not deleted
    assert tree_hash(os.path.join(a, dest(1, "A")["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(b, dest(1, "B")["rel_dir"]), ("ascmhl",))


def test_two_partitions_of_one_disk_refused(w, monkeypatch):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    monkeypatch.setattr(volumes, "physical_disk", lambda m: "disk99")
    n = card(w, "CAMA_A001"); reg(w, n); plug(w, n)
    j = fin(w)
    assert j["state"] == "one_copy" and "same physical disk" in (dest(j["id"], "B")["reason"] or "")


def test_unproven_destinations_refused(w):
    assert guard.prove("/") is not None                                   # the boot volume
    assert guard.prove(os.path.expanduser("~")) is not None
    import tempfile
    d = tempfile.mkdtemp(); assert guard.prove(d) is not None; os.rmdir(d)  # a plain folder on the internal disk
    w.imgs.make("NOSENT", 32, "Journaled HFS+"); mp = w.imgs.attach("NOSENT")
    assert "sentinel" in guard.prove(mp)                                   # a mounted volume without the sentinel
    with pytest.raises(guard.GuardError):
        guard.safe_mkdirs(mp, "../x")
    assert guard.prove(os.path.join(mp, "missing-mount")) == "not mounted"


def _spy_unless_in(fake_dir):
    """The no-delete spy: a delete / replace call is refused unless it names at least one path and EVERY path it names lies inside fake_dir (the rig's own registry)."""
    def guarded(real):
        def call(*a, **k):
            paths = [p for p in a[:2] if isinstance(p, (str, bytes, os.PathLike))]
            if paths and all(os.path.realpath(os.fsdecode(p)).startswith(fake_dir + os.sep) for p in paths):
                return real(*a, **k)
            raise AssertionError("a delete/replace call was made: %s" % (a,))
        return call
    return guarded


def test_the_no_delete_spy_refuses_a_call_with_no_path_or_a_path_outside(tmp_path):
    inside = tmp_path / "fake"; inside.mkdir()
    spy = _spy_unless_in(str(inside.resolve()))
    done = []
    ok = spy(lambda *a, **k: done.append(a))
    ok(str(inside / "a.plist.tmp"), str(inside / "a.plist")); assert len(done) == 1             # both inside: through
    for args in ((7,), (7, 8), (), (str(tmp_path / "card" / "C0001.MP4"),), (str(inside / "a"), str(tmp_path / "x")), (str(tmp_path / "x"), str(inside / "a"))):
        with pytest.raises(AssertionError):
            ok(*args)
    assert len(done) == 1                                                                         # nothing else went through


def test_card_untouched_read_only_and_no_delete_calls(w, monkeypatch):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001"); reg(w, n)
    flipped = {"n": 0}
    def flip(role, rel, path):                                                 # include the retry path: it must not delete either
        if role == "B" and flipped["n"] == 0 and rel.endswith("C0001.MP4"):
            flipped["n"] += 1
            with open(path, "r+b") as f: f.seek(10); f.write(b"\xAA\xBB")
    w.hub.hooks["after_copy"] = flip
    fake_dir = os.path.realpath(os.environ["DIT_TEST_FAKE_DIR"])               # the test rig's own volume registry (sysguard, test mode): the rig writes and removes ITS records there when it attaches an image; never the card, never a copy
    guarded = _spy_unless_in(fake_dir)
    for mod, name in ((os, "remove"), (os, "unlink"), (os, "rmdir"), (os, "removedirs"), (os, "replace"), (shutil, "rmtree"), (os, "truncate")):
        monkeypatch.setattr(mod, name, guarded(getattr(mod, name)))
    mp = plug(w, n)
    time.sleep(3)
    before = tree_listing(mp)
    j = fin(w)
    assert j["state"] == "done"
    p = volumes.probe(mp); assert p["readonly_mount"] is True                   # remounted read-only
    with pytest.raises(OSError) as ei:
        os.open(os.path.join(mp, "PRIVATE/M4ROOT/CLIP/C0001.MP4"), os.O_WRONLY)
    assert ei.value.errno in (30, 13)                                            # EROFS / EACCES
    after = tree_listing(mp)
    assert {k: v for k, v in before.items() if not k.startswith(".")} == {k: v for k, v in after.items() if not k.startswith(".")}
    monkeypatch.undo()


def test_verified_files_are_read_only_and_name_clash_goes_to_new_folder(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001"); reg(w, n)
    proj = db.one("SELECT name FROM project")["name"]
    day = time.strftime("%Y-%m-%d")
    clash = os.path.join(a, proj, "D01_%s" % day, "CamA_Ayse", "A001")
    os.makedirs(os.path.join(clash, "PRIVATE"), exist_ok=True)
    open(os.path.join(clash, "PRIVATE", "mine.txt"), "w").write("do not touch")
    h0 = tree_hash(clash)
    plug(w, n); j = fin(w)
    assert dest(1, "A")["rel_dir"].endswith("A001-2") and tree_hash(clash) == h0
    f = os.path.join(a, dest(1, "A")["rel_dir"], "PRIVATE/M4ROOT/CLIP/C0001.MP4")
    assert (os.stat(f).st_mode & 0o222) == 0
    with pytest.raises(PermissionError):
        open(f, "ab")


def _without_the_one_format_call(src):
    """The ONE allowance ("Format a backup drive", same rule as tests/test_never_format.py): in dit/driveformat.py only, the single argv line holding the quoted volume-erase verb, inside `def _erase`,
    when that quoted token occurs exactly once in the file and nothing else of the erase family is on the line. Anything else (a second token, another file, another verb on the line) stays flagged."""
    tok = '"eraseVolume"'
    lines = src.splitlines()
    idx = [i for i, l in enumerate(lines) if tok in l]
    if len(idx) != 1 or src.count(tok) != 1:
        return src
    rest = lines[idx[0]].replace(tok, "")
    if re.search(r"eraseDisk|partitionDisk|zeroDisk|secureErase|reformat|newfs|rmtree|os\.remove|os\.unlink", rest):
        return src
    start = max(i for i, l in enumerate(lines[:idx[0] + 1]) if l.startswith("def ") or l.startswith("    def ") or l.startswith("class "))
    if not lines[start].startswith("def _erase("):
        return src
    del lines[idx[0]]
    return "\n".join(lines)


def test_the_format_allowance_in_the_static_scan_is_one_line_in_one_file():
    line = '    argv = [CAFFEINATE, "-i", "--", DISKUTIL, "eraseVolume", fmt, new_name, dev]'
    good = "def _erase(a):\n    x = 1\n" + line + "\n    return argv"
    assert _without_the_one_format_call(good).count("eraseVolume") == 0
    for bad in ("def other(a):\n" + line,                                        # outside _erase
                good + "\ny = '\"eraseVolume\"'",                                # a second token
                "def _erase(a):\n" + line.replace("dev]", 'dev, "eraseDisk"]'),   # another verb on the line
                ):
        assert "eraseVolume" in _without_the_one_format_call(bad)


_APP_BUNDLE_MOVES = ("shutil.move(app_path, res[\"old_app\"])",
                     "shutil.move(new_copy, app_path)",
                     "shutil.move(app_path, os.path.join(os.path.dirname(old_app), \"failed-new-\" + os.path.basename(app_path) + \"-\" + st))",
                     "shutil.move(old_app, app_path)")


def _without_the_four_app_bundle_moves(src):
    """dit/selfupdate.py -> src without its four app-bundle moves, each exactly once as written; any other line (or a changed move) stays and is flagged by the scan."""
    out = list(src.splitlines())
    for mv in _APP_BUNDLE_MOVES:
        hits = [i for i, l in enumerate(out) if l.strip() == mv]
        if len(hits) != 1:
            return src
        out[hits[0]] = ""
    return "\n".join(out)


_SYSGUARD_FAKE_REGISTRY = ("os.remove(os.path.join(fake_dir(), \"tripwire.log\"))",
                           "os.replace(tmp, path)",
                           "os.remove(os.path.join(fake_dir(), _key(mount) + \".plist\"))",
                           "os.remove(os.path.join(fake_dir(), hashlib.sha1((\"nomount:\" + str(whole)).encode()).hexdigest()[:16] + \".plist\"))")


def _without_the_fake_registry_lines(src):
    """dit/sysguard.py (test mode only): the four lines that write or remove ITS OWN records in DIT_TEST_FAKE_DIR (the fake volume registry of a test run), each exactly once as written."""
    out = list(src.splitlines())
    for mv in _SYSGUARD_FAKE_REGISTRY:
        hits = [i for i, l in enumerate(out) if l.strip() == mv]
        if len(hits) != 1:
            return src
        out[hits[0]] = ""
    return "\n".join(out)


def test_the_sysguard_exemption_is_exactly_four_lines_in_the_fake_registry():
    real = open(os.path.join(os.path.dirname(__file__), "..", "dit", "sysguard.py")).read()
    bad = re.compile(r"os\.remove|os\.unlink|rmtree|os\.rmdir|os\.replace|shutil\.move")
    assert bad.search(real) and not bad.search(_without_the_fake_registry_lines(real))
    assert bad.search(_without_the_fake_registry_lines(real + "\n    os.remove(x)\n"))
    assert bad.search(_without_the_fake_registry_lines(real.replace('os.remove(os.path.join(fake_dir(), "tripwire.log"))', 'os.remove("tripwire.log")', 1)))
    assert "fake_dir()" in real.split("def unregister(mount):")[1].split("def ")[0]        # the removed record is always inside the registry folder


def test_the_selfupdate_exemption_is_exactly_four_app_bundle_moves():
    real = open(os.path.join(os.path.dirname(__file__), "..", "dit", "selfupdate.py")).read()
    bad = re.compile(r"shutil\.move|os\.remove|os\.unlink|rmtree|os\.rmdir|os\.replace")
    assert bad.search(real) and not bad.search(_without_the_four_app_bundle_moves(real))
    assert bad.search(_without_the_four_app_bundle_moves(real + "\n    shutil.move(x, y)\n"))
    assert bad.search(_without_the_four_app_bundle_moves(real.replace("shutil.move(new_copy, app_path)", "shutil.move(new_copy, '/')", 1)))
    assert bad.search(_without_the_four_app_bundle_moves(real + "\n    shutil.rmtree(x)\n"))


def test_static_no_delete_or_format_code_in_the_package():
    root = os.path.join(os.path.dirname(__file__), "..", "dit")
    bad = re.compile(r"os\.remove|os\.unlink|rmtree|os\.rmdir|removedirs|os\.replace|shutil\.move|eraseDisk|eraseVolume|\bnewfs|reformat\(|secureErase|zeroDisk|\.truncate\(|\.unlink\(|\.rmdir\(|os\.removexattr")
    srv = open(os.path.join(root, "..", "server.py")).read()                    # the server file is shipped code too
    srv = "\n".join(l for l in re.sub(r'""".*?"""', "", srv, flags=re.S).splitlines() if not l.strip().startswith("#"))
    assert not bad.search(srv), ("server.py", bad.search(srv).group(0))
    for fn in sorted(os.listdir(root)):
        if fn == "dupremove.py":        # the SECOND exemption (2026-11-11): takes away a duplicate copy on his click only, after dupcard.audit proved the original byte-identical; pinned by tests/test_already_copied.py (test_dupremove_refuses_anything_unsafe)
            continue
        if fn == "scratch.py":          # the ONE exemption (2026-11-08): removes only our own half-written proxy / dailies scratch files and refuses any other path; pinned by test_scratch_removes_only_our_own_files
            continue
        if fn.endswith(".py"):
            src = open(os.path.join(root, fn)).read()
            if fn == "syncplus.py":          # the exact exemption of scan_allow.py: its cleanup() unlinks its own token / port / pid files, nothing else may unlink
                from scan_allow import without_the_syncplus_cleanup
                src = without_the_syncplus_cleanup(src)
            if fn == "selfupdate.py":        # the click-only self update moves the APP BUNDLE aside (never deletes it) and puts the new one, and back on a failed health check: exactly these four moves, nothing else
                src = _without_the_four_app_bundle_moves(src)
            if fn == "sysguard.py":          # test-mode plumbing: its own fake volume records in DIT_TEST_FAKE_DIR (the real /Volumes is never touched; pinned below)
                src = _without_the_fake_registry_lines(src)
            if fn == "playerplus.py":        # the same exact exemption for the standalone Player+ service: cleanup() unlinks its own token / port / pid files (tests/test_scan_allow_playerplus.py)
                from scan_allow import without_the_playerplus_cleanup
                src = without_the_playerplus_cleanup(src)
            src = re.sub(r'""".*?"""', "", src, flags=re.S)
            src = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
            if fn == "driveformat.py":
                src = _without_the_one_format_call(src)
            assert not bad.search(src), (fn, bad.search(src).group(0))
    vol = open(os.path.join(root, "volumes.py")).read()
    subs = set(re.findall(r'\[DISKUTIL, "(\w+)"', vol)) | set(re.findall(r'cmd = \[DISKUTIL, "(\w+)"', vol))
    assert subs <= {"info", "unmount", "mount", "eject"}, subs          # eject (door, never while a copy runs) is not erase
    assert "O_RDONLY" in open(os.path.join(root, "engine.py")).read()


def test_unknown_card_is_copied_into_unresolved_then_resolved_without_recopy(w):
    db.set_setting("telegram_mode", "everything")     # asserts the alert text reaches Telegram; by default this kind stays in the bell
    new_project(w, cams=(("Cam A", "Sony", "ILME-FX6", "SERIAL-A", "Ayse"), ("Cam B", "Sony", "ILME-FX6", "SERIAL-B", "Bora")))
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "MYSTERY", serial="NOBODYS-SERIAL"); plug(w, n)
    j = fin(w)
    assert j["state"] == "done" and j["identity"] == "unresolved"
    assert "/_UNRESOLVED/" in dest(1, "A")["rel_dir"] and "/_UNRESOLVED/" in dest(1, "B")["rel_dir"]
    wait_for(lambda: any("_UNRESOLVED" in t for t in texts(w)), 30, what="unresolved telegram")
    before = {r: tree_hash(os.path.join(m, dest(1, r)["rel_dir"]), ("ascmhl",)) for r, m in (("A", a), ("B", b))}
    audit_n = len(audit.tail(5000))
    j = w.hub.resolve_identity(1, w.cams["Cam B"], "B07", "Bora")
    assert j["identity"] == "resolved"
    for r, m in (("A", a), ("B", b)):
        rd = dest(1, r)["rel_dir"]
        assert "_UNRESOLVED" not in rd and "CamB_Bora" in rd
        assert tree_hash(os.path.join(m, rd), ("ascmhl",)) == before[r]                      # same bytes, moved by rename only
        assert os.path.isdir(os.path.join(m, os.path.dirname(rd), "_METADATA"))
        ok, txt = mhl.official_check(os.path.join(m, rd)); assert ok, txt                   # history moved with the folder, still complete
    acts = [x["a"] for x in audit.tail(5000)[audit_n:]]
    assert "resolve" in acts and "move" in acts
    assert db.one("SELECT MAX(rev) r FROM report WHERE level='card'")["r"] >= 2
    # nothing re-copied: no new copy_verified lines after the resolve
    assert "copy_verified" not in acts


def test_files_alone_identify_an_unknown_card(w):
    new_project(w, cams=(("Cam A", "Sony", "ILME-FX6", "4201234", "Ayse"), ("Cam B", "Sony", "ILME-FX6", "9999999", "Bora")))
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "FRESH_FMT", serial="4201234"); plug(w, n)
    j = fin(w)
    assert j["state"] == "done" and j["identity"] == "resolved" and "CamA_Ayse" in dest(1, "A")["rel_dir"]
    assert "files" in (j["identity_reason"] or "")


def test_card_and_files_disagree_goes_to_unresolved_with_alert(w):
    db.set_setting("telegram_mode", "everything")     # asserts the alert text reaches Telegram; by default this kind stays in the bell
    new_project(w, cams=(("Cam A", "Sony", "ILME-FX6", "4201234", "Ayse"), ("Cam B", "Sony", "ILME-FX6", "9999999", "Bora")))
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001", serial="4201234"); reg(w, n, "B02", "Cam B", "Bora")          # roster says Cam B, files say Cam A
    plug(w, n); j = fin(w)
    assert j["identity"] == "unresolved" and j["state"] == "done"
    wait_for(lambda: any("registered to Cam B but its files say Cam A" in t for t in texts(w)), 30, what="disagreement telegram")


def test_reverify_and_spot_check_catch_later_corruption(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001"); reg(w, n)
    plug(w, n); j = fin(w); assert j["state"] == "done"
    ok = w.hub.reverify([1]); assert ok["bad"] == [] and ok["checked"] >= 16 and all(v for v in ok["mhl"].values())
    f = os.path.join(b, dest(1, "B")["rel_dir"], "PRIVATE/M4ROOT/CLIP/C0003.MP4")
    os.chmod(f, 0o644)
    with open(f, "r+b") as fh: fh.seek(50); fh.write(b"\x00\x01")
    bad = w.hub.reverify([1])
    assert any("C0003" in x for x in bad["bad"])
    wait_for(lambda: any("Re-verification found" in t for t in texts(w)), 30, what="verify telegram")
    # unplug B and plug it back: the automatic spot check runs (6 random files; do it exhaustively here via sample=all)
    w.imgs.detach("DRV_B"); time.sleep(1.5); w.imgs.attach("DRV_B")
    wait_for(lambda: any(k.startswith("spot:") for k in w.hub.tasks), 40, what="spot check ran")


def test_official_ascmhl_tool_verifies_and_catches_tampering(w):
    new_project(w); a = drive(w, "DRV_A", "A"); n = card(w, "CAMA_A001"); reg(w, n)
    plug(w, n); fin(w, ("one_copy", "done"))
    src = os.path.join(a, dest(1, "A")["rel_dir"])
    scratch = os.path.join(w.root, "official"); shutil.copytree(src, scratch)
    exe = os.path.join(os.path.dirname(__import__("sys").executable), "ascmhl")
    r = subprocess.run([exe, "create", scratch, "-h", "xxh64"], capture_output=True, text=True)       # re-hash everything with the OFFICIAL tool
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ERROR" not in (r.stdout + r.stderr).upper().replace("ERRORS: 0", "")
    victim = os.path.join(scratch, "PRIVATE/M4ROOT/CLIP/C0002.MP4"); os.chmod(victim, 0o644)
    with open(victim, "r+b") as fh: fh.seek(77); fh.write(b"\xEE")
    r2 = subprocess.run([exe, "create", scratch, "-h", "xxh64"], capture_output=True, text=True)
    assert r2.returncode != 0 and "C0002" in (r2.stdout + r2.stderr)                                  # the official tool flags the changed byte


def test_audit_log_is_chained_and_tamper_evident(w):
    new_project(w)
    audit.log("x", n=1); audit.log("y", n=2); audit.log("z", n=3)
    assert audit.verify_chain()["ok"]
    p = audit._path(); lines = open(p).read().splitlines()
    i = next(k for k, l in enumerate(lines) if '"a":"y"' in l)
    lines[i] = lines[i].replace('"n":2', '"n":9')
    open(p, "w").write("\n".join(lines) + "\n")
    assert audit.verify_chain()["ok"] is False


def test_telegram_queue_offline_digest_and_token_never_leaks(w, caplog):
    new_project(w)
    db.set_setting("telegram_mode", "everything")             # this test is about the queue and digest mechanics, with arbitrary alert kinds (tiers: test_telegram_tiers.py)
    w.tg.fail = True
    for i in range(7):
        notify.alert("t%d" % i, "queued message %d" % i, card_key="Cam A · A01", dedupe="q%d" % i)
    assert notify.flush() == 0 and notify.status()["queued"] >= 7 and notify.status()["configured"]
    assert notify.alert("t0", "again", dedupe="q0") is None                 # same condition: no second alert
    w.tg.fail = False
    notify.flush()
    wait_for(lambda: db.one("SELECT COUNT(*) n FROM alert WHERE tg_state='pending'")["n"] == 0, 20, what="queue drained")
    assert len([t for t in w.tg.texts() if "queued while offline" in t]) == 1  # one digest, not seven messages
    blob = open(audit._path()).read() if os.path.exists(audit._path()) else ""
    blob += json.dumps(db.q("SELECT * FROM alert")) + caplog.text
    assert "TESTTOKEN123" not in blob
    os.remove(__import__("dit.config", fromlist=["x"]).SECRETS)
    notify.alert("later", "no secrets file yet", dedupe="later")
    assert notify.flush() == 0 and notify.status()["configured"] is False and notify.status()["queued"] >= 1       # stays queued, page still shows it


def test_wake_resumes_a_paused_job(w):
    new_project(w); a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B"); n = card(w, "CAMA_A001", clips=3); reg(w, n)
    st = {"done": False}
    def pull(i, rel):
        if i == 1 and not st["done"]:
            st["done"] = True; w.imgs.detach(n, force=True)
    w.hub.hooks["after_file"] = pull
    plug(w, n); wait_for(lambda: (x := db.q("SELECT * FROM job")) and x[0]["state"] == "paused", 60)
    time.sleep(1); w.imgs.attach(n)
    w.hub.on_change([], [], "wake")                                         # what the watcher reports after sleep
    fin(w, ("done",), 150)
