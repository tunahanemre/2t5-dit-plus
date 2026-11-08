"""Card safety C.1: every row of the naming table parses its example names; the old parser's wrong readings (F6) are pinned."""
from dit import gaps, ident


def P(fam, stem):
    return gaps.parse(fam, stem)


def test_f6_reel_is_not_the_clip_number():
    p = P("red", "A001_C003_0818AB_001")
    assert (p["reel"], p["clip"], p["seg"]) == (1, 3, "001")                      # the old parser read 1 (the reel) as the clip
    p = P("bmd", "A001_08151234_C001")
    assert (p["reel"], p["clip"]) == (1, 1)
    p = P("arri", "A001C003_220818_R1AB")
    assert (p["cam"], p["reel"], p["clip"]) == ("A", 1, 3)


def test_each_family_example_parses():
    cases = [("sony", "C0004", 4), ("canon_cinema", "A001C001_221108AB_CANON_01P", 1), ("canon_cinema", "A001D002_221108AB", 1002), ("canon_eos", "MVI_0004", 4), ("canon_eos", "IMG_1234", 1234),
             ("dji", "DJI_0004", 4), ("dji", "DJI_20240101120000_0007_D", 7), ("gopro", "GX010123", 123), ("gopro", "GH020123", 123), ("gopro", "GOPR0123", 123), ("gopro", "GP020123", 123),
             ("lumix", "P1000123", 1000123), ("iphone", "IMG_0042", 42), ("zoom", "ZOOM0007", 7), ("zoom", "ZOOM0007_Tr1", 7), ("tascam", "TASCAM_0003", 3),
             ("rec_date_take", "220918_003", 3), ("insta360", "VID_20240101_120000_00_001", 1)]
    for fam, stem, n in cases:
        p = P(fam, stem)
        assert p is not None, (fam, stem)
        assert gaps.number_of(fam, p) == n, (fam, stem, gaps.number_of(fam, p))


def test_gopro_chapters_and_dji_stills_share_one_number():
    assert gaps.number_of("gopro", P("gopro", "GX010123")) == gaps.number_of("gopro", P("gopro", "GX020123"))
    assert gaps.number_of("dji", P("dji", "DJI_0004")) == 4          # DJI_0004.JPG has the same stem: stills count in the sequence


def test_unknown_names_return_none():
    assert P("sony", "clip") is None and P("red", "VID_0001") is None and P("gopro", "random") is None


def test_family_detection_by_names_and_brand_hint():
    assert gaps.detect_family(["A001_C003_0818AB", "A001_C004_0818AB"])["id"] == "red"
    assert gaps.detect_family(["C0001", "C0002"])["id"] == "sony"
    assert gaps.detect_family(["IMG_0001", "IMG_0002"], "Apple iPhone 15")["id"] == "iphone"
    assert gaps.detect_family(["IMG_0001", "IMG_0002"], "Canon R5")["id"] == "canon_eos"
    assert gaps.detect_family(["xyz", "abc"]) is None


def test_every_row_has_evidence_words_and_no_sample_file_claim():
    for r in ident.CLIPNAMES:
        assert set(r["evidence"]) == {"naming", "counter"} and set(r["evidence"].values()) <= {ident.OFF, ident.UNV}      # no real card has been opened yet: never "sample file"
        assert r["gap_default"] or r.get("why_off")
