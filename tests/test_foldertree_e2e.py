"""Folder structure builder, end to end on sandbox disk images (spec v2 section 16): the three required cases, per-role failure with the Copy-to-A choice, pinning, naming,
roll counters, card record + CARDINFO.json in the MHL, nothing on a card. Real cards and drives are disk images from tests/helpers.py; the hub is the real one."""
import json, os, sys, time, shutil
import pytest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash, tree_listing
from dit import db, foldertree as ft, projects, engine, cardinfo, notify

TODAY = time.strftime("%Y-%m-%d")
TWO_CAMS = (("Cam A", "Sony", "ILME-FX6", "4201234", "Ayse"), ("Cam B", "Sony", "ILME-FX6", "4209999", "Bora"))


def tree_project(w, cams=TWO_CAMS, name="2026-11-TEST-DIT"):
    db.set_setting("default_folder_template", "2T5")
    return new_project(w, cams, name)


def jobs():
    return db.q("SELECT * FROM job ORDER BY id")


def finish(states=("done", "one_copy", "attention", "failed", "blocked", "waiting", "mhl_error"), n=1, timeout=120):
    def f():
        js = jobs()
        return js if len(js) >= n and all(j["state"] in states for j in js[:n]) and js[n - 1]["state"] in states else None
    return wait_for(f, timeout, what="job state")


def offload(w, name, serial, n, clips=2, **kw):
    card(w, name, serial=serial, clips=clips, seed=n)
    plug(w, name)
    return finish(n=n)[n - 1]


def fixed_dirs(mp, proj):
    return {p for p in ft.fixed_paths(ft.builtin_2t5(), proj) if os.path.isdir(os.path.join(mp, p))}


def alldirs(mp, internal=False):
    return {os.path.relpath(os.path.join(r, d), mp) for r, ds, _ in os.walk(mp) for d in ds if not d.startswith(".") and (internal or not any(x.startswith("_") for x in os.path.relpath(os.path.join(r, d), mp).split("/")))}


def dirs_outside_cards(mp):
    """Directories of the structure itself: everything above the roll folders (the cards' own folders are not the structure)."""
    out = set()
    for d in alldirs(mp):
        parts = d.split("/")
        if any(p.startswith("D0") and "-R" in p and "-RV-" in p or "-RA-" in p for p in parts):
            continue
        if "ascmhl" in parts or any(p.startswith("_") for p in parts):
            continue
        out.add(d)
    return out


def roll_path(proj, cam="CAMA", n=1, day=1, date=TODAY):
    return "%s/00-ASSETs/00-VIDEOs/%s/%s" % (proj, ft.day_dir(day, date), ft.roll_dir(day, "RV", cam, n))


# ---- 1. the first offload creates the full empty tree on both drives, before the first byte ----
def test_first_offload_creates_the_17_folders_on_both_drives_before_the_first_byte(w, monkeypatch):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    seen = {}
    real_run = engine.Offload.run
    def spy(self):
        for role, d in self.dests.items():
            seen[role] = {p for p in ft.fixed_paths(ft.builtin_2t5(), "2026-11-TEST-DIT") if os.path.isdir(os.path.join(d["root"], p))}
            seen[role + "_files"] = sum(len(fs) for _r, _d, fs in os.walk(os.path.join(d["root"], "2026-11-TEST-DIT")))
        return real_run(self)
    monkeypatch.setattr(engine.Offload, "run", spy)
    sig = tree_hash(os.path.join(w.imgs.root, ".."), skip=("img",)) if False else None
    j = offload(w, "CAMA_A001", "4201234", 1)
    assert j["state"] == "done", j
    full = set(ft.fixed_paths(ft.builtin_2t5(), "2026-11-TEST-DIT"))
    assert len(full) == 17
    assert seen["A"] == full and seen["B"] == full                         # all 17 existed on both drives when the copy started...
    assert seen["A_files"] == 0 and seen["B_files"] == 0                   # ...and nothing had been copied yet
    pa, pb = (os.path.join(m, "2026-11-TEST-DIT") for m in (a, b))
    sa = {os.path.relpath(x, a) for x in alldirs(a) if True}
    assert dirs_outside_cards(a) == dirs_outside_cards(b)
    for mp in (a, b):                                                      # empty except the roll folder's way down
        for p in full:
            kids = os.listdir(os.path.join(mp, p))
            assert all(not os.path.isfile(os.path.join(mp, p, k)) for k in kids), (p, kids)
    d = {x["role"]: x for x in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}
    assert d["A"]["rel_dir"] == d["B"]["rel_dir"] == roll_path("2026-11-TEST-DIT")                  # D01-<mm>-<dd><MON>/D01-RV-CAMA-R01
    assert tree_hash(os.path.join(a, d["A"]["rel_dir"]), ("ascmhl",)) == tree_hash(os.path.join(b, d["B"]["rel_dir"]), ("ascmhl",))
    lay = json.loads(j["layout_json"])
    assert (lay["day_n"], lay["roll_no"], lay["cam_slug"], lay["kind"]) == (1, 1, "CAMA", "RV") and j["roll_no"] == 1 and j["tree_rev"] == 1


# ---- 2. a second offload adds only its own folders ----
def test_second_offload_adds_only_the_new_token_folders_and_leaves_the_first_alone(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    j1 = offload(w, "CAMA_A001", "4201234", 1)
    assert j1["state"] == "done"
    p = "2026-11-TEST-DIT"
    before = {m: alldirs(m) for m in (a, b)}
    first_listing = {m: tree_listing(os.path.join(m, roll_path(p))) for m in (a, b)}
    j2 = offload(w, "CAMB_A001", "4209999", 2)
    assert j2["state"] == "done", j2
    for m in (a, b):
        new = alldirs(m) - before[m]
        assert new and all(x.startswith(roll_path(p, "CAMB")) for x in new), new       # everything new is inside the new camera's roll folder
        assert os.path.isdir(os.path.join(m, roll_path(p, "CAMB")))
        assert tree_listing(os.path.join(m, roll_path(p))) == first_listing[m]           # the first roll: same files, same sizes, same times
    j3 = offload(w, "CAMA_A002", "4201234", 3)
    assert j3["state"] == "done" and db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j3["id"],))["rel_dir"] == roll_path(p, "CAMA", 2)       # same camera again: R02 in the same day folder
    # a new shoot day adds only its day folder and roll
    before = {m: alldirs(m) for m in (a, b)}
    projects.add_day(w.pid, TODAY)
    j4 = offload(w, "CAMA_A003", "4201234", 4)
    assert j4["state"] == "done"
    r4 = db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j4["id"],))["rel_dir"]
    assert r4 == roll_path(p, "CAMA", 3, day=2)                                          # continuous roll count across days by default: R03 on day 2
    for m in (a, b):
        new = alldirs(m) - before[m]
        assert all(x.startswith("%s/00-ASSETs/00-VIDEOs/%s" % (p, ft.day_dir(2, TODAY))) for x in new), new


def test_roll_count_can_restart_each_day(w):
    tree_project(w)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    cur = ft.current(w.pid)
    ft.save(w.pid, cur["tree"], cur["rev"], "t", roll_reset_daily=True)
    offload(w, "CAMA_A001", "4201234", 1)
    offload(w, "CAMA_A002", "4201234", 2)
    projects.add_day(w.pid, TODAY)
    j3 = offload(w, "CAMA_A003", "4201234", 3)
    assert db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j3["id"],))["rel_dir"].endswith("D02-RV-CAMA-R01")
    assert [j["roll_no"] for j in jobs()] == [1, 2, 1]


# ---- 3. a drive that already has some of the folders ----
def test_a_drive_that_already_has_some_of_the_folders_is_completed_not_changed(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    p = "2026-11-TEST-DIT"
    os.makedirs(os.path.join(b, p, "00-assets", "00-VIDEOs"))                                   # the media folder exists already, in different case
    os.makedirs(os.path.join(b, p, "01-DOCs"))
    open(os.path.join(b, p, "01-DOCs", "keep.txt"), "w").write("mine")
    os.makedirs(os.path.join(b, p, "X-OLD"))
    j = offload(w, "CAMA_A001", "4201234", 1)
    assert j["state"] == "done", j
    assert open(os.path.join(b, p, "01-DOCs", "keep.txt")).read() == "mine"
    assert os.path.isdir(os.path.join(b, p, "X-OLD"))
    tops = os.listdir(os.path.join(b, p))
    assert len(tops) == len({t.casefold() for t in tops}), tops                               # no duplicate folders
    assert "00-assets" in tops and "00-ASSETs" not in tops                                    # the existing name was kept, not renamed
    for mp in (a, b):
        assert all(os.path.isdir(os.path.join(mp, x)) for x in ft.fixed_paths(ft.builtin_2t5(), p) if True), mp
    assert {x.casefold() for x in dirs_outside_cards(a)} <= {x.casefold() for x in dirs_outside_cards(b)}      # the same folders on both, whatever the case of the pre-existing one
    assert db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='B'", (j["id"],))["rel_dir"].casefold() == roll_path(p).casefold()


# ---- per-role failure: Copy to A now / Wait for B ----
def break_b(b, p="2026-11-TEST-DIT"):
    os.makedirs(os.path.join(b, p))
    open(os.path.join(b, p, "01-DOCs"), "w").write("a file where a folder must be")


def test_backup_b_cannot_be_prepared_the_job_waits_and_asks_and_never_starts_a_silently(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    break_b(b)
    card(w, "CAMA_A001", serial="4201234", clips=2)
    mp = plug(w, "CAMA_A001")
    hash0 = tree_hash(mp)
    j = wait_for(lambda: (jobs() or [None])[0] if jobs() and jobs()[0]["state"] == "waiting" else None, 60, what="the job to wait")
    st = json.loads(j["role_choice"])
    assert st["state"] == "ask" and "B" in st["failed"] and st["ok"] == ["A"]
    assert "You can choose to copy to A now and finish B when it is fixed" in j["reason"] and "is a file, not a folder" in j["reason"]
    time.sleep(2)                                                                       # a reconcile or two: it must stay put
    j = jobs()[0]
    assert j["state"] == "waiting" and j["id"] not in w.hub.running
    assert not os.path.exists(os.path.join(a, roll_path("2026-11-TEST-DIT")))                # nothing copied, not even the roll folder, on A
    assert db.q("SELECT 1 FROM job_file_dest WHERE job_id=? AND state!='pending'", (j["id"],)) == []
    assert tree_hash(mp) == hash0                                                       # the card was not touched
    assert any(x["kind"] == "role_choice" for x in db.q("SELECT kind FROM alert WHERE active=1"))
    # the answer: Copy to A now. B stays open, the card is NOT safe to format yet.
    w.hub.choose_role(j["id"], "copy_now")
    j = wait_for(lambda: jobs()[0] if jobs()[0]["state"] in ("one_copy", "done", "attention") else None, 120, what="A to finish")
    d = {x["role"]: x for x in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}
    assert d["A"]["state"] == "complete" and d["B"]["state"] in ("missing", "failed") and j["state"] == "one_copy", (j["state"], d)
    assert j["unsafe"] == 1 or j["state"] != "done"
    assert os.path.isdir(os.path.join(a, roll_path("2026-11-TEST-DIT")))
    # fix B and press Retry: B finishes by itself, into the same pinned folder name
    os.remove(os.path.join(b, "2026-11-TEST-DIT", "01-DOCs"))
    w.hub.retry(j["id"])
    j = wait_for(lambda: jobs()[0] if jobs()[0]["state"] == "done" else None, 120, what="B to finish")
    d = {x["role"]: x for x in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}
    assert d["A"]["state"] == d["B"]["state"] == "complete" and d["A"]["rel_dir"] == d["B"]["rel_dir"] == roll_path("2026-11-TEST-DIT") and j["unsafe"] == 0


def test_wait_for_b_keeps_the_job_waiting_and_retry_asks_again(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    break_b(b)
    card(w, "CAMA_A001", serial="4201234", clips=2)
    plug(w, "CAMA_A001")
    j = wait_for(lambda: (jobs() or [None])[0] if jobs() and jobs()[0]["state"] == "waiting" else None, 60, what="the job to wait")
    w.hub.choose_role(j["id"], "wait")
    time.sleep(1.5)
    assert jobs()[0]["state"] == "waiting" and json.loads(jobs()[0]["role_choice"]).get("waiting") is True
    w.hub.retry(j["id"])                                                                # B is still broken: it asks again instead of starting A
    wait_for(lambda: jobs()[0]["state"] == "waiting" and json.loads(jobs()[0]["role_choice"] or "{}").get("state") == "ask", 30, what="asked again")
    os.remove(os.path.join(b, "2026-11-TEST-DIT", "01-DOCs"))
    w.hub.retry(j["id"])
    wait_for(lambda: jobs()[0]["state"] == "done", 120, what="both copies")


def test_no_backup_drive_can_prepare_its_folders_blocks_the_job_with_a_reason(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    break_b(b); break_b(a)
    card(w, "CAMA_A001", serial="4201234", clips=2)
    plug(w, "CAMA_A001")
    j = wait_for(lambda: (jobs() or [None])[0] if jobs() and jobs()[0]["state"] == "blocked" else None, 60, what="blocked")
    assert "Not started. No backup drive could create its folders. Nothing was copied." in j["reason"]


def test_choose_without_a_pending_question_is_refused(w):
    tree_project(w)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    j = offload(w, "CAMA_A001", "4201234", 1)
    with pytest.raises(ValueError):
        w.hub.choose_role(j["id"], "copy_now")


# ---- the layout is pinned on the job ----
def test_a_tree_edited_between_a_and_b_changes_nothing_for_that_job(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A")                                                         # only A is connected: one copy only
    j = offload(w, "CAMA_A001", "4201234", 1)
    assert j["state"] == "one_copy"
    p = "2026-11-TEST-DIT"
    cur = ft.current(w.pid)
    t2 = json.loads(json.dumps(cur["tree"]))
    for n, _c, _d in ft.walk(t2):
        if n["name"] == "00-VIDEOs" and n["role"] is None and n["children"] and n["children"][0]["children"][0].get("role") == "footage":
            n["name"] = "00-FOOTAGE"
    ft.save(w.pid, t2, cur["rev"], "t")
    b = drive(w, "DRV_B", "B")                                                         # B arrives after the edit
    j = wait_for(lambda: jobs()[0] if jobs()[0]["state"] == "done" else None, 120, what="B to catch up")
    d = {x["role"]: x for x in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}
    assert d["B"]["rel_dir"] == d["A"]["rel_dir"] == roll_path(p) and j["tree_rev"] == 1       # B used the pinned layout, not the edited tree
    assert os.path.isdir(os.path.join(b, p, "00-ASSETs", "00-VIDEOs")) and not os.path.exists(os.path.join(b, p, "00-ASSETs", "00-FOOTAGE"))
    j2 = offload(w, "CAMA_A002", "4201234", 2)                                         # the NEXT card uses the new tree
    assert "00-FOOTAGE" in db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j2["id"],))["rel_dir"] and j2["tree_rev"] == 2


def test_a_resumed_or_retried_job_keeps_its_path_and_its_roll_number(w):
    tree_project(w)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    j = offload(w, "CAMA_A001", "4201234", 1)
    before = (j["layout_json"], j["roll_no"], db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))["rel_dir"])
    wait_for(lambda: j["id"] not in w.hub.running, 120, what="the finished job to leave the running set (its reports and thumbnails are still being made; a retry under a running job is refused: F18)")
    w.hub.retry(j["id"])
    time.sleep(1.5)
    j2 = jobs()[0]
    assert (j2["layout_json"], j2["roll_no"], db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))["rel_dir"]) == before
    assert len(jobs()) == 1


# ---- a foreign folder with the roll's name is never adopted ----
def test_a_folder_already_called_like_the_roll_folder_is_not_adopted(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    p = "2026-11-TEST-DIT"
    for mp in (a, b):
        os.makedirs(os.path.join(mp, roll_path(p), "SOMEONES-OWN"))
        open(os.path.join(mp, roll_path(p), "SOMEONES-OWN", "x.txt"), "w").write("not ours")
    j = offload(w, "CAMA_A001", "4201234", 1)
    assert j["state"] == "done", j
    d = {x["role"]: x for x in db.q("SELECT * FROM job_dest WHERE job_id=?", (j["id"],))}
    assert d["A"]["rel_dir"] == roll_path(p) + "-2" and d["B"]["rel_dir"] == roll_path(p) + "-2"
    assert os.listdir(os.path.join(a, roll_path(p))) == ["SOMEONES-OWN"]                       # the foreign folder is untouched
    assert any(x["kind"] == "folder_suffix" for x in db.q("SELECT kind FROM alert"))


# ---- nothing on a card ----
def test_a_card_is_never_written_and_never_a_destination(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    card(w, "CAMA_A001", serial="4201234", clips=2)
    mp = plug(w, "CAMA_A001")
    h = tree_hash(mp)
    j = finish()[0]
    assert j["state"] == "done" and tree_hash(mp) == h
    assert not any(n.startswith("2026-") for n in os.listdir(mp))
    # a card that someone assigned as a destination is refused, with the card untouched
    assert ft.destination_refusal(mp, "A", source_path=mp) and "card" in ft.destination_refusal(mp, "A", source_path=mp)


# ---- the card record, CARDINFO.json and the MHL ----
def test_the_card_record_is_stored_written_beside_the_roll_and_listed_in_the_mhl(w):
    tree_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    j = offload(w, "CAMA_A001", "4201234", 1)
    assert j["state"] == "done", j
    rec = cardinfo.for_job(j)
    assert rec["volume_name"] and rec["volume_uuid"] and rec["capacity"] and rec["filesystem"]
    assert rec["serial_kind"] in ("reader", "none") and rec["serial_kind"] != "card"
    assert not any("smart" in k.lower() for k in rec)
    for mp, role in ((a, "A"), (b, "B")):
        d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (j["id"], role))
        f = os.path.join(mp, d["rel_dir"], "D01-RV-CAMA-R01-CARDINFO.json")
        body = json.load(open(f))
        assert body["card"]["volume_uuid"] == rec["volume_uuid"] and body["camera_slug"] == "CAMA" and body["roll"] == 1 and body["job_id"] == j["id"]
        assert "smart" not in json.dumps(body).lower()
        assert "_" not in os.path.basename(f).replace("CARDINFO", "")                      # dashes only
        listed = set(__import__("dit.mhl", fromlist=["x"]).entries(d["mhl_path"]))
        assert os.path.basename(f) in {os.path.basename(x) for x in listed}                # the MHL covers it
        assert d["mhl_ok"] == 1
    mhl_text = open(db.one("SELECT mhl_path FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))["mhl_path"]).read()
    assert "uuid " + rec["volume_uuid"] in mhl_text and "volume " in mhl_text                 # the MHL comment names the card
    assert cardinfo.line(rec).startswith("Card: ")
    assert not os.path.exists(os.path.join(w.imgs.attached["CAMA_A001"][1], "D01-RV-CAMA-R01-CARDINFO.json"))


def test_the_job_report_has_a_source_card_section_with_the_serial_labeled_by_its_kind(w):
    from dit import config
    tree_project(w)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    offload(w, "CAMA_A001", "4201234", 1)
    wait_for(lambda: db.q("SELECT 1 FROM report WHERE level='card' AND fmt='html'"), 90, what="the card report")
    p = db.q("SELECT path FROM report WHERE level='card' AND fmt='html'")[0]["path"]
    p = p if os.path.isabs(p) else os.path.join(config.DATA, p)
    body = open(p).read()
    # since the 2026-11-11 report restyle the card facts are ONE block headed "Camera and card" (the older "Source card" section is gone); the serial is still labeled by its kind
    assert "Camera and card" in body and "Source card" not in body and "Card serial (registered)" in body and "CAMA_A001" in body and "No serial could be read from this card or its reader." in body
    assert "smart" not in body.lower()


# ---- a recorder card (BWF) is filed by its FILES: unresolved first, then resolved by the user -> moved into the audio folder as RA ----


def recorder_card(w, name, originator):
    def fill(mp):
        os.makedirs(os.path.join(mp, "SOUND"), exist_ok=True)
        for i in range(2):
            write_bwf(os.path.join(mp, "SOUND", "T%03d.WAV" % i), originator, "%sA%03d" % (originator, i))
    w.imgs.make(name, 64, "ExFAT")
    w.imgs.prefill(name, fill)
    return plug(w, name)


def test_a_recorder_card_lands_in_the_audio_folder_as_ra_from_its_files(w):
    tree_project(w, (("Cam A", "Sony", "ILME-FX6", "4201234", "Ayse"), ("SD 688", "Sound Devices", "688", "SD1", "Cem")))
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    recorder_card(w, "SDCARD", "SD688")
    j = finish(states=("done", "one_copy", "attention", "failed", "blocked"))[0]
    assert j["kind"] == "RA" and j["cam_slug"] == "SD688" and j["state"] == "done"
    r = rel_of(j)
    assert r == "2026-11-TEST-DIT/00-ASSETs/02-AUDIOs/%s/%s" % (ft.day_dir(1, TODAY), ft.roll_dir(1, "RA", "SD688", 1)) == rel_of(j, "B")
    assert os.path.isdir(os.path.join(a, r)) and os.path.isdir(os.path.join(b, r)) and not os.path.exists(os.path.join(a, "2026-11-TEST-DIT", "00-ASSETs", "00-VIDEOs", ft.day_dir(1, TODAY)))
    assert json.loads(j["card_json"])["clip_type"] == "AUDIO"


def test_a_card_whose_files_name_no_camera_is_filed_later_into_the_tree_when_you_choose_the_camera(w):
    tree_project(w, (("Cam A", "Sony", "ILME-FX6", "4201234", "Ayse"), ("SD 688", "Sound Devices", "688", "SD1", "Cem")))
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    recorder_card(w, "SDCARD", "UNKNOWNREC")
    j = finish(states=("done", "one_copy", "attention", "failed", "blocked"))[0]
    assert j["identity"] == "unresolved" and "/_UNRESOLVED/" in rel_of(j) and j["kind"] == "RA", (j["identity"], rel_of(j), j["kind"])
    assert j["layout_json"] is None
    assert os.path.isdir(os.path.join(a, "2026-11-TEST-DIT", "00-ASSETs", "00-VIDEOs")) and not os.path.exists(os.path.join(a, "2026-11-TEST-DIT", "00-ASSETs", "02-AUDIOs", ft.day_dir(1, TODAY)))    # the tree exists, the card is not filed yet
    stamp = json.loads(j["guess_json"])["unresolved_stamp"]
    w.hub.resolve_identity(j["id"], w.cams["SD 688"], "S01", "Cem", False)
    j = jobs()[0]
    r = rel_of(j)
    assert r == "2026-11-TEST-DIT/00-ASSETs/02-AUDIOs/%s/%s" % (ft.day_dir(1, TODAY), ft.roll_dir(1, "RA", "SD688", 1)), r
    assert rel_of(j, "B") == r and os.path.isdir(os.path.join(a, r)) and os.path.isdir(os.path.join(b, r))
    assert not os.path.exists(os.path.join(a, "2026-11-TEST-DIT", "_UNRESOLVED", stamp, "CARD"))              # moved, not copied (the empty stamp folder is the original behavior)
    assert j["roll_no"] == 1 and j["cam_slug"] == "SD688" and db.one("SELECT mhl_ok FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))["mhl_ok"] == 1


def write_bwf(path, originator, ref, seconds=1, rate=48000):
    """A tiny Broadcast WAV (fmt + bext + data, 16 bit stereo silence): enough for volumes.sound_family to call the volume a recorder card. No numpy needed."""
    import struct
    def chunk(cid, body):
        return cid + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")
    pcm = b"\0" * (rate * seconds * 4)
    bext = b"".ljust(256, b"\0") + originator.encode().ljust(32, b"\0") + ref.encode().ljust(32, b"\0") + b"2026-11-09" + b"10:00:00" + struct.pack("<II", 0, 0) + struct.pack("<H", 1) + b"\0" * 64 + b"\0" * 190
    body = b"WAVE" + chunk(b"fmt ", struct.pack("<HHIIHH", 1, 2, rate, rate * 4, 4, 16)) + chunk(b"bext", bext) + chunk(b"data", pcm)
    open(path, "wb").write(b"RIFF" + struct.pack("<I", len(body)) + body)


def rel_of(j, role="A"):
    return db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role=?", (j["id"], role))["rel_dir"]



def test_kind_of_source_reads_files_not_folder_names(tmp_path):
    (tmp_path / "VIDEO").mkdir(); (tmp_path / "VIDEO" / "a.wav").write_bytes(b"x")                    # a folder called VIDEO holding audio is audio
    assert ft.kind_of_source(str(tmp_path)) == ("RA", "AUDIO")
    (tmp_path / "AUDIO").mkdir(); (tmp_path / "AUDIO" / "b.mov").write_bytes(b"x")
    assert ft.kind_of_source(str(tmp_path)) == ("RV", "MIXED")
    p2 = tmp_path / "p2"; p2.mkdir(); (p2 / "x.CR3").write_bytes(b"x")
    assert ft.kind_of_source(str(p2)) == ("RP", "STILLS")
    p3 = tmp_path / "p3"; p3.mkdir()
    assert ft.kind_of_source(str(p3)) == ("RV", "VIDEO")


# ---- legacy projects keep their layout ----
def test_a_legacy_project_is_untouched_by_the_builder(w):
    db.set_setting("default_folder_template", "legacy")
    new_project(w, TWO_CAMS)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    j = offload(w, "CAMA_A001", "4201234", 1)
    assert j["state"] == "done" and j["layout_json"] is None
    rel = db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j["id"],))["rel_dir"]
    assert rel.startswith("2026-11-TEST-DIT/D01_%s/" % TODAY)
    assert not os.path.exists(os.path.join(a, "2026-11-TEST-DIT", "00-ASSETs"))


def test_switch_to_a_structure_with_apply_from_day_keeps_the_earlier_days_on_the_original_layout(w):
    db.set_setting("default_folder_template", "legacy")
    new_project(w, TWO_CAMS)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    j1 = offload(w, "CAMA_A001", "4201234", 1)
    assert j1["layout_json"] is None
    conv = ft.from_legacy(ft.legacy_tpl(w.pid))["tree"]
    ft.save(w.pid, ft.builtin_2t5(), None, "t", apply_from_day=2, started_from="2T5")
    j2 = offload(w, "CAMA_A002", "4201234", 2)
    assert j2["layout_json"] is None                                                  # still day 1: the original layout
    projects.add_day(w.pid, TODAY)
    j3 = offload(w, "CAMA_A003", "4201234", 3)
    assert j3["layout_json"] is not None and "/00-ASSETs/00-VIDEOs/" in db.one("SELECT rel_dir FROM job_dest WHERE job_id=? AND role='A'", (j3["id"],))["rel_dir"]
    ft.use_original_layout(w.pid)
    projects.add_day(w.pid, TODAY)
    j4 = offload(w, "CAMA_A004", "4201234", 4)
    assert j4["layout_json"] is None
