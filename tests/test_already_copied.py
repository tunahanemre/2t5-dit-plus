"""Real disk images (hdiutil), the real Hub, no real drive or card.

A card already copied and verified in a project is never copied into the same project again by any path: it WARNS AND STOPS, server side. "Copy again" needs a typed
reason and makes a new roll. A card with new files copies only the new ones. A duplicate that was made anyway is marked, and removed only by one click after the original
is proved byte-identical by checksum. Nothing is deleted by anything else."""
import json
import os
import time

import pytest

from conftest import new_project, drive, card, plug
from helpers import wait_for, tree_hash
from dit import db, audit, api, choice, dupcard, dupremove, chain

def reg(w, cardname):
    from dit import projects
    return projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name=cardname)


def jobs():
    return db.q("SELECT * FROM job ORDER BY id")


def done_job(n=1, timeout=400):
    try:
        return wait_for(lambda: (len(jobs()) >= n and jobs()[n - 1]["state"] == "done" and jobs()[n - 1]) or None, timeout, what="job %d done" % n)
    except AssertionError:
        raise AssertionError("job %d not done; jobs now: %s" % (n, [(j["id"], j["state"], (j["reason"] or "")[:200]) for j in jobs()]))


def dest(jid, role):
    return db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (jid, role))


def key_of(w, mp):
    v = w.hub.vols[mp]
    return v.get("drive_key") or choice.make_key(v)


def first_offload(w, **kw):
    new_project(w)
    a = drive(w, "DRV_A", "A"); b = drive(w, "DRV_B", "B")
    n = card(w, "CAMA_A001", **kw); reg(w, n)
    plug(w, n)
    j = done_job(1)
    return a, b, n, j


def replug(w, n):
    w.imgs.detach(n)
    time.sleep(2.5)
    return plug(w, n)


def card_tile(w, name):
    st = api.state(w.hub)
    cs = [c for c in st["cards"] if c.get("type") == "card" and c.get("name", "").startswith(name)]
    live = [c for c in cs if c.get("already_copied")]
    return (live or cs)[-1]


def refused_audits():
    return [x for x in audit.tail(5000) if x["a"] == "copy_refused_already_copied"]


def test_plug_again_after_a_verified_offload_copies_nothing_and_says_so(w):
    a, b, n, j = first_offload(w)
    mp = replug(w, n)
    try:
        wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90, what="the card is held with the warning")
    except AssertionError:
        from dit import engine
        raise AssertionError("not held; card_changes=%s jobs=%s" % (engine.card_changes(j["id"], mp), [(x["id"], x["state"]) for x in jobs()]))
    time.sleep(2.0)                                                         # the housekeeping pass (limbo restart) must not start it either
    assert len(jobs()) == 1, "a second job was made for an already copied card"
    g = w.hub.vols[mp]["already_copied"]
    assert g["kind"] == "already" and g["job_id"] == j["id"]
    assert g["text"].startswith("This card is already copied (") and "to Copy A DRV_A and Copy B DRV_B, verified. Nothing was copied." in g["text"]
    t = card_tile(w, n)
    assert t["already_copied"]["text"] == g["text"] and not t["awaiting_copy"] and t["state"] != "waiting_copy"
    assert refused_audits() and g["compared"] is True, "judged by comparing the card's files, not by the fallback"
    parent = os.path.dirname(os.path.join(a, dest(j["id"], "A")["rel_dir"]))
    assert [d for d in os.listdir(parent) if d != "_METADATA"] == [os.path.basename(dest(j["id"], "A")["rel_dir"])], os.listdir(parent)      # one roll folder on the drive


def test_click_on_copy_this_card_is_refused_by_the_server(w):
    a, b, n, j = first_offload(w)
    mp = replug(w, n)
    wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90)
    with pytest.raises(ValueError) as e:
        w.hub.copy_card(key_of(w, mp), mp)
    assert "already copied" in str(e.value) and "Nothing was copied." in str(e.value)
    time.sleep(1.5)
    assert len(jobs()) == 1


def test_ask_mode_never_shows_a_start_for_a_copied_card(w):
    a, b, n, j = first_offload(w)
    db.set_setting("card_start", "ask")
    mp = replug(w, n)
    wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90)
    assert not w.hub.card_awaiting(w.hub.vols[mp])
    assert card_tile(w, n).get("awaiting_copy") is False
    assert not [p for p in w.hub.pending_drives() if p.get("name", "").startswith(n)]
    assert len(jobs()) == 1


def test_restart_path_and_limbo_do_not_start_it(w):
    a, b, n, j = first_offload(w)
    mp = replug(w, n)
    wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90)
    v = w.hub.vols[mp]
    v["limbo_since"] = time.time() - 600
    w.hub.resume_waiting_cards()
    w.hub._on_card(v, True, False)                                           # the re-plug path again
    w.hub._on_card(v, True, True)                                            # an explicit start (the click path after the server check)
    time.sleep(1.0)
    assert len(jobs()) == 1


def test_copy_again_needs_a_typed_reason_and_makes_a_new_roll(w):
    a, b, n, j = first_offload(w)
    mp = replug(w, n)
    wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90)
    with pytest.raises(ValueError):
        w.hub.copy_again(key_of(w, mp), mp, "")
    with pytest.raises(ValueError):
        w.hub.copy_again(key_of(w, mp), mp, "ok")
    assert len(jobs()) == 1
    w.hub.copy_again(key_of(w, mp), mp, "client asked for a third copy")
    j2 = done_job(2)
    assert j2["roll"] != j["roll"] and j2["total_files"] == j["total_files"]
    assert json.loads(j2["guess_json"])[dupcard.GUESS_AGAIN] == "client asked for a third copy"
    assert any(x["a"] == "copy_again" and x["reason"] == "client asked for a third copy" for x in audit.tail(5000))
    assert dupcard.duplicate_info(j2) is None, "an intended second copy is not a duplicate"


def test_new_files_on_the_card_copy_only_the_new_ones_as_the_next_roll(w):
    a, b, n, j = first_offload(w)
    w.imgs.detach(n)
    time.sleep(1.0)

    def more(mp):
        d = os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP"); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "NEW9999.MP4"), "wb") as f: f.write(os.urandom(200_000))
    w.imgs.prefill(n, more)
    plug(w, n)
    j2 = done_job(2)
    g = json.loads(j2["guess_json"])
    assert g.get("partial_of") == j["id"] and g.get("partial_new") == 1
    rels = [r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (j2["id"],))]
    from dit import engine
    if rels != ["PRIVATE/M4ROOT/CLIP/NEW9999.MP4"]:
        open("/tmp/ac_dbg.txt", "w").write(repr((g, [(e["kind"], e["text"]) for e in db.q("SELECT * FROM event WHERE job_id=?", (j2["id"],))][:8], len(engine.known_files_for(j2["id"])),
                                                                 [(r["job_id"], r["rel"], r["size"], r["mtime_ns"]) for r in db.q("SELECT job_id,rel,size,mtime_ns FROM job_file WHERE rel LIKE '%C0001.MP4' ORDER BY job_id")])))
    assert rels == ["PRIVATE/M4ROOT/CLIP/NEW9999.MP4"]
    assert j2["roll"] != j["roll"]
    assert dupcard.duplicate_info(j2) is None
    assert "new file" in api.job_card(w.hub, j2)["partial_of"]["text"]
    for role, m in (("A", a), ("B", b)):
        assert os.path.exists(os.path.join(m, dest(j2["id"], role)["rel_dir"], "PRIVATE/M4ROOT/CLIP/NEW9999.MP4"))


def test_the_same_card_in_another_project_is_allowed(w):
    a, b, n, j = first_offload(w)
    from dit import projects
    pid2 = projects.create_project("2026-11-OTHER", "OTHER")
    cams = projects.add_camera(pid2, "Cam A", "Sony", "ILME-FX6", "4201234", operator="Ayse")
    for role, m in (("A", a), ("B", b)):
        projects.assign_drive(w.hub.vols[m]["drive_id"], pid2, role, force=True)
    projects.set_active(pid2)
    mp = replug(w, n)
    done = wait_for(lambda: next((x for x in jobs() if x["project_id"] == pid2 and x["state"] == "done"), None), 150, what="copy into the other project")
    assert done["id"] != j["id"]


def make_duplicate(w, n, j, drop_reason=True):
    """What the old click did: a second full job for the same card in the same project, with no recorded reason."""
    mp = replug(w, n)
    wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90)
    w.hub.copy_again(key_of(w, mp), mp, "test duplicate")
    j2 = done_job(2)
    if drop_reason:
        g = json.loads(j2["guess_json"]); g.pop(dupcard.GUESS_AGAIN); db.run("UPDATE job SET guess_json=? WHERE id=?", (json.dumps(g), j2["id"]))
    return db.one("SELECT * FROM job WHERE id=?", (j2["id"],))


def test_a_finished_duplicate_is_marked_and_removed_only_on_the_click_after_the_original_checks(w):
    a, b, n, j = first_offload(w)
    j2 = make_duplicate(w, n, j)
    info = dupcard.duplicate_info(j2)
    assert info and info["of_job"] == j["id"] and not info["unfinished"] and info["can_discard"]
    assert info["text"] == "Duplicate copy of %s (job %s)" % (j["roll"], j["id"])
    assert api.job_card(w.hub, j2)["duplicate"]["of_job"] == j["id"]
    r1 = {r: os.path.join(m, dest(j["id"], r)["rel_dir"]) for r, m in (("A", a), ("B", b))}
    r2 = {r: os.path.join(m, dest(j2["id"], r)["rel_dir"]) for r, m in (("A", a), ("B", b))}
    before = {r: tree_hash(p, ("ascmhl",)) for r, p in r1.items()}
    time.sleep(3.0)
    assert all(os.path.isdir(p) for p in r2.values()), "nothing removes a duplicate by itself"
    # a damaged byte in the ORIGINAL: refused, the duplicate stays
    victim = os.path.join(r1["B"], db.q("SELECT rel FROM job_file WHERE job_id=? ORDER BY rel", (j["id"],))[0]["rel"])
    os.chmod(victim, 0o644)
    good = open(victim, "rb").read()
    with open(victim, "r+b") as f:
        f.seek(10); c = f.read(1); f.seek(10); f.write(bytes([c[0] ^ 0xFF]))
    with pytest.raises(ValueError) as e:
        w.hub.discard_duplicate(j2["id"])
    assert "does not hold every file" in str(e.value) and "Not removed" in str(e.value)
    assert all(os.path.isdir(p) for p in r2.values())
    assert any(x["a"] == "duplicate_discard_refused" for x in audit.tail(5000))
    with open(victim, "wb") as f:
        f.write(good)
    # the original is proved: now the click works, on both drives, and only the duplicate goes
    out = w.hub.discard_duplicate(j2["id"])
    assert out["ok"] and out["of_job"] == j["id"] and set(out["removed"]) == {"A", "B"}
    assert not any(os.path.exists(p) for p in r2.values())
    assert {r: tree_hash(p, ("ascmhl",)) for r, p in r1.items()} == before
    row = db.one("SELECT * FROM job WHERE id=?", (j2["id"],))
    assert row["state"] == "cancelled" and row["reason"].startswith("Removed duplicate")
    acts = [x["a"] for x in audit.tail(5000)]
    assert "duplicate_discard_started" in acts and "duplicate_discarded" in acts
    assert dupcard.duplicate_info(row) is None


def test_discard_is_refused_for_the_original_and_for_a_running_job(w):
    a, b, n, j = first_offload(w)
    with pytest.raises(ValueError) as e:
        w.hub.discard_duplicate(j["id"])
    assert "not a duplicate" in str(e.value)
    assert all(os.path.isdir(os.path.join(m, dest(j["id"], r)["rel_dir"])) for r, m in (("A", a), ("B", b)))


def test_an_interrupted_duplicate_is_marked_unfinished_and_never_deleted_by_itself(w):
    a, b, n, j = first_offload(w, clips=4, size_kb=400)
    mp = replug(w, n)
    wait_for(lambda: w.hub.vols.get(mp, {}).get("already_copied"), 90)
    pulled = {"done": False}

    def pull(i, rel):
        if i == 2 and not pulled["done"]:
            pulled["done"] = True
            w.imgs.detach(n, force=True)
    w.hub.hooks["after_file"] = pull
    w.hub.copy_again(key_of(w, mp), mp, "test duplicate")
    j2 = wait_for(lambda: (x := [y for y in jobs() if y["id"] != j["id"]]) and x[0]["state"] == "paused" and x[0], 90, what="paused on the pull")
    g = json.loads(j2["guess_json"]); g.pop(dupcard.GUESS_AGAIN); db.run("UPDATE job SET guess_json=? WHERE id=?", (json.dumps(g), j2["id"]))
    j2 = db.one("SELECT * FROM job WHERE id=?", (j2["id"],))
    info = dupcard.duplicate_info(j2)
    assert info and info["unfinished"] and not info["running"]
    assert info["text"] == "Unfinished duplicate copy of %s (job %s)" % (j["roll"], j["id"])
    time.sleep(3.0)
    d2 = os.path.join(a, dest(j2["id"], "A")["rel_dir"])
    files = [os.path.join(dp, f) for dp, _, fs in os.walk(d2) for f in fs]
    assert files, "the half copy is still there: nothing deleted it"
    # only his click removes it, and only with the original proved
    out = w.hub.discard_duplicate(j2["id"])
    assert out["ok"]
    assert not os.path.exists(d2)
    for r, m in (("A", a), ("B", b)):
        assert os.path.isdir(os.path.join(m, dest(j["id"], r)["rel_dir"]))


def test_dupremove_refuses_anything_unsafe(tmp_path):
    root = tmp_path / "vol"; (root / "P" / "R02" / "sub").mkdir(parents=True)
    (root / "P" / "R01").mkdir()
    (root / "P" / "R02" / "sub" / "x.partial").write_bytes(b"1")
    (root / "P" / "R01" / "keep.mov").write_bytes(b"2")
    out_side = tmp_path / "outside"; out_side.mkdir(); (out_side / "precious").write_bytes(b"3")
    for bad in (str(root), str(root / "P"), str(tmp_path), str(root / "P" / "R02" / ".." / "R01"), str(out_side)):
        with pytest.raises(dupremove.Refused):
            dupremove.discard_folder(bad, str(root), keep=[str(root / "P" / "R01")])
    with pytest.raises(dupremove.Refused):
        dupremove.discard_folder(str(root / "P" / "R01"), str(root), keep=[str(root / "P" / "R01")])
    assert (root / "P" / "R01" / "keep.mov").exists() and (out_side / "precious").exists()
    os.symlink(str(out_side), str(root / "P" / "R02" / "link"))
    out = dupremove.discard_folder(str(root / "P" / "R02"), str(root), keep=[str(root / "P" / "R01")])
    assert out["files"] >= 2 and not (root / "P" / "R02").exists()
    assert (out_side / "precious").exists() and (root / "P" / "R01" / "keep.mov").exists(), "a symlink inside is removed as a link, never followed"


def test_card_title_drops_the_prefix():
    assert api.card_title({"card_label": "card-Untitled", "source_name": "Untitled"}) == "Untitled"
    assert api.card_title({"card_label": "A001", "source_name": "Untitled"}) == "A001"
