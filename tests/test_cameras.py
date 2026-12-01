"""Camera catalogue + per-format rule table (2026-11-01). No real camera card has been seen: every sample name below is built from the
maker's documented pattern, and the rules must not claim 'sample file' evidence."""
import os, re, pytest
from conftest import new_project
from dit import cameras, db, ident, projects, volumes
from test_gear import ITEMS

WORDS = {"official doc", "sample file", "unverified"}
SCOPE = ["Pocket Cinema Camera 6K Pro", "FX3", "FX30", "FX6", "FX9", "EOS R5", "EOS R5 C", "EOS C70", "C100", "C200", "C300 (Mark I)", "C300 Mark II",
         "C300 Mark III", "C500 (Mark I)", "C500 Mark II", "HERO6 Black", "HERO13 Black", "MAX2", "Insta360", "Osmo Action", "Osmo Pocket 3"]


def test_every_camera_in_scope_is_listed_with_a_known_rule_and_honest_evidence():
    names = " | ".join(c["brand"] + " " + c["model"] for c in cameras.CATALOGUE)
    for n in SCOPE:
        assert n in names, n
    rules = {r["id"] for r in ident.FORMAT_RULES}
    ids = [c["id"] for c in cameras.CATALOGUE]
    assert len(ids) == len(set(ids))
    for c in cameras.CATALOGUE:
        assert c["rule"] in rules and c["slots"] and c["fs"] and c["hfs"] in (True, False)
        assert set(c["ev"].values()) <= WORDS and "sample file" not in c["ev"].values()      # nothing has been opened from a real camera yet
    for r in ident.FORMAT_RULES:
        assert r["evidence"] and set(r["evidence"].values()) <= WORDS and "sample file" not in r["evidence"].values() and r["verified"] and "fs" in r


def test_arri_red_and_venice_are_in_the_roster_and_honestly_unverified():
    for mid, word in (("arri-alexa", "ALEXA"), ("red-dsmc", "Komodo"), ("sony-venice", "VENICE")):
        c = cameras.by_id(mid)
        assert c and word in c["model"] and set(c["ev"].values()) == {"unverified"}
    assert not cameras.by_id("arri-alexa")["hfs"]


def test_only_blackmagic_lists_hfs_plus():
    assert [c["id"] for c in cameras.CATALOGUE if c["hfs"]] == ["bmd-pocket-6k-pro"]
    assert cameras.by_id("bmd-pocket-6k-pro")["ev"]["fs"] == "official doc"
    assert cameras.by_id("canon-c70")["ev"]["fs"] == "official doc" and cameras.by_id("sony-fx3")["ev"]["fs"] == "official doc"


@pytest.mark.parametrize("rule,name", [
    ("sony", "C0001.MP4"), ("canon", "A001C001_261101AB_CANON.MXF"), ("canon", "B002D014_261101ZZ_CANON_01P.MXF"), ("canon", "A001C003_261101XY_CANON.CRM"),
    ("gopro", "GH010001.MP4"), ("gopro", "GX020001.MP4"), ("gopro", "GL010001.LRV"), ("gopro", "GH010001.THM"),
    ("insta360", "VID_20260101_120000_00_001.insv"), ("insta360", "LRV_20260101_120000_01_001.insv"),
    ("bmd", "A001_11011530_C001.braw"), ("bmd", "Blackmagic Pocket Cinema Camera_1_2026-11-01_1530_C0001.braw"), ("dji", "DJI_0001.MP4")])
def test_documented_names_match_their_rule(rule, name):
    r = next(x for x in ident.FORMAT_RULES if x["id"] == rule)
    assert re.compile(r["naming"], re.I).search(name), (rule, name)


def test_canon_clip_letter_and_reel_include_d_clips(tmp_path):
    for n in ("A001C001_261101AB_CANON.MXF", "B002D014_261101ZZ_CANON.MXF"):
        (tmp_path / n).write_bytes(b"x")
    ev = ident.read_evidence(str(tmp_path))
    assert sorted(ev["letters"]) == ["A", "B"] and "canon" in ev["formats"]


def test_gopro_chapters_and_insta_pairs_are_visible_as_one_take(tmp_path):
    d = tmp_path / "DCIM" / "100GOPRO"; d.mkdir(parents=True)
    for n in ("GH010007.MP4", "GH020007.MP4", "GL010007.LRV", "GH010007.THM"):
        (d / n).write_bytes(b"x")
    assert "gopro" in ident.read_evidence(str(tmp_path))["formats"]


def test_assets_units_are_a_shortcut_and_every_model_is_in_one_list(w):
    new_project(w)
    from dit import gear
    gear.upsert_items(ITEMS + [{"uid": "A-0037x", "code": "FLM-01-010", "category": "Filming", "group": "Cameras", "name": "Blackmagic Pocket Cinema Camera 6K Pro",
                                 "status": "CONFIRMED", "ids": [], "specs": []}])
    L = cameras.listing()
    fx6 = next(m for m in L["models"] if m["id"] == "sony-fx6")
    assert fx6["units"] and fx6["units"][0]["serial"] == "4201234" and fx6["units"][0]["code"] == "FLM-01-010"
    bm = next(m for m in L["models"] if m["id"] == "bmd-pocket-6k-pro")
    assert bm["units"][0]["serial"] is None                                          # Assets has no serial for it: the UI says so
    assert next(m for m in L["models"] if m["id"] == "canon-c70")["units"] == []
    assert not any(k in m for m in L["models"] for k in ("owned", "hired_ok", "rented")) and "other_owned" not in L


def test_camera_is_model_plus_name_serial_optional_and_nothing_written_to_assets(w):
    pid = new_project(w)
    from dit import gear
    gear.upsert_items(ITEMS)
    before = db.q("SELECT * FROM gear ORDER BY uid")
    with pytest.raises(projects.Refused):
        projects.add_camera(pid, "Cam R", model_id="nope")
    with pytest.raises(TypeError):
        projects.add_camera(pid, "Cam R", model_id="canon-c70", rented=True)                  # there is no rented flag any more
    cid = projects.add_camera(pid, "Cam R", model_id="canon-c70")                              # no serial, no inventory pick: fine
    r = db.one("SELECT * FROM camera WHERE id=?", (cid,))
    assert (r["brand"], r["model_id"], r["body_serial"], r["gear_uid"]) == ("Canon", "canon-c70", None, None) and "XF-AVC" in r["formats"]
    fx = next(m for m in cameras.listing()["models"] if m["id"] == "sony-fx6")["units"][0]
    c2 = projects.add_camera(pid, "Cam S", model_id="sony-fx6", gear_uid=fx["uid"])           # an Assets unit fills in the serial
    assert db.one("SELECT body_serial FROM camera WHERE id=?", (c2,))["body_serial"] == "4201234"
    assert db.q("SELECT * FROM gear ORDER BY uid") == before and db.one("SELECT COUNT(*) n FROM gear WHERE sync_state='new'")["n"] == 0


def test_serial_is_learnt_from_the_clips_when_the_camera_has_none(w):
    pid = new_project(w, cams=(("Cam A", "Sony", "ILME-FX6", "", "Ayse"),))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,camera_id,identity,source_name) VALUES(?,?,?,?,?,?,?)", (pid, 1, "done", db.now(), w.cams["Cam A"], "resolved", "X"))
    w.hub._camera_agreement(jid, [{"technical": {"body_serial": "4201234", "camera": "ILME-FX6"}}])
    assert db.one("SELECT body_serial FROM camera WHERE id=?", (w.cams["Cam A"],))["body_serial"] == "4201234"
    jid2 = db.run("INSERT INTO job(project_id,day_id,state,created,camera_id,identity,source_name) VALUES(?,?,?,?,?,?,?)", (pid, 1, "done", db.now(), w.cams["Cam A"], "resolved", "Y"))
    w.hub._camera_agreement(jid2, [{"technical": {"body_serial": "9999999", "camera": "ILME-FX6"}}])       # a different serial later is a mismatch, never overwritten
    assert db.one("SELECT body_serial FROM camera WHERE id=?", (w.cams["Cam A"],))["body_serial"] == "4201234"
    assert db.q("SELECT 1 FROM alert WHERE kind='camera_mismatch'")


def test_camera_check_uses_the_body_model_not_the_encoder_string(w):
    """BREK finding 3: the clips' `camera` string was the ENCODER ("AVC Coding") or the maker alone; the body the header names (body_make + body_model) decides."""
    pid = new_project(w, cams=(("Cam A", "Fujifilm", "X-T20", "", "Ayse"), ("Cam B", "Blackmagic Design", "Pocket Cinema Camera 6K Pro", "", "Ben")))
    def run(label, tech):
        jid = db.run("INSERT INTO job(project_id,day_id,state,created,camera_id,identity,source_name) VALUES(?,?,?,?,?,?,?)", (pid, 1, "done", db.now(), w.cams[label], "resolved", "X" + label))
        w.hub._camera_agreement(jid, [{"technical": tech}])
        return db.q("SELECT * FROM alert WHERE kind='camera_mismatch' AND job_id=?", (jid,))
    assert not run("Cam A", {"camera": "AVC Coding", "body_make": "FUJIFILM", "body_model": "X-T20"})
    assert not run("Cam B", {"camera": "Blackmagic Design", "body_make": "Blackmagic Design", "body_model": "Blackmagic Pocket Cinema Camera 6K Pro"})
    bad = run("Cam A", {"camera": "AVC Coding", "body_make": "Canon", "body_model": "EOS R5"})              # a different body is still caught
    assert bad and "Canon EOS R5" in bad[0]["text"]
    assert run("Cam A", {"camera": "Canon EOS R5"})                                                         # no body model in the file: the old comparison still works


def test_hfs_plus_card_remounts_read_only_and_locks_nothing_on_the_source(w):
    """A Blackmagic HFS+ card: remount read-only works, the source cannot be written or chmod'ed (the 0444 lock is for COPIES on our drives)."""
    w.imgs.make("BMDHFS", 24, "Journaled HFS+")
    w.imgs.prefill("BMDHFS", lambda mp: open(os.path.join(mp, "A001_11011530_C001.braw"), "wb").write(b"braw"))
    mp = w.imgs.attach("BMDHFS")
    v = volumes.probe(mp)
    assert v["readonly_mount"] is False
    ok, note = volumes.remount_readonly(v)
    assert ok, note
    mp2 = [m for m in volumes.list_mounts(w.imgs.vols) if "BMDHFS" in m][0]
    assert volumes.probe(mp2)["readonly_mount"] is True
    f = os.path.join(mp2, "A001_11011530_C001.braw")
    with pytest.raises(OSError):
        open(f, "ab")
    with pytest.raises(OSError):
        os.chmod(f, 0o644)
    with pytest.raises(OSError):
        os.mkdir(os.path.join(mp2, ".Spotlight-V100"))
    assert open(f, "rb").read() == b"braw"
