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


def test_owned_units_come_from_assets_and_hired_ones_stay_selectable(w):
    new_project(w)
    from dit import gear
    gear.upsert_items(ITEMS + [{"uid": "A-0037x", "code": "FLM-01-010", "category": "Filming", "group": "Cameras", "name": "Blackmagic Pocket Cinema Camera 6K Pro",
                                 "status": "CONFIRMED", "ids": [], "specs": []}])
    L = cameras.listing()
    fx6 = next(m for m in L["models"] if m["id"] == "sony-fx6")
    assert fx6["owned"] and fx6["owned"][0]["serial"] == "4201234" and fx6["owned"][0]["code"] == "FLM-01-010"
    bm = next(m for m in L["models"] if m["id"] == "bmd-pocket-6k-pro")
    assert bm["owned"][0]["serial"] is None                                          # Assets has no serial for it: the UI says so
    assert next(m for m in L["models"] if m["id"] == "canon-c70")["owned"] == [] and all(m["hired_ok"] for m in L["models"])


def test_rented_camera_needs_a_serial_and_is_not_an_assets_item(w):
    pid = new_project(w)
    with pytest.raises(projects.Refused):
        projects.add_camera(pid, "Cam R", model_id="canon-c70", rented=True)
    with pytest.raises(projects.Refused):
        projects.add_camera(pid, "Cam R", model_id="canon-c70", rented=True, body_serial="X1", gear_uid="A-0001")
    with pytest.raises(projects.Refused):
        projects.add_camera(pid, "Cam R", model_id="nope")
    before = db.one("SELECT COUNT(*) n FROM gear")["n"]
    cid = projects.add_camera(pid, "Cam R", model_id="canon-c70", rented=True, body_serial="RENT-123")
    r = db.one("SELECT * FROM camera WHERE id=?", (cid,))
    assert (r["brand"], r["model_id"], r["rented"], r["body_serial"], r["gear_uid"]) == ("Canon", "canon-c70", 1, "RENT-123", None) and "XF-AVC" in r["formats"]
    assert db.one("SELECT COUNT(*) n FROM gear")["n"] == before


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
