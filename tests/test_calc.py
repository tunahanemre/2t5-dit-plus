"""Camera / codec library and calculator (dit/calc.py). Pure functions plus the shipped data; no server."""
import json, os, sys
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dit import calc


ARRI_MATCHED = set(__import__("json").load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "vendor", "arri-verification.json")))["matching"])


def test_shipped_library_loads_and_every_row_names_its_source_and_evidence():
    lib = calc.load()
    assert lib["entries"], "the bundled library must not be empty (the app works offline)"
    for e in lib["entries"]:
        assert e["source"].startswith("http"), e["id"]
        assert e["evidence"] in ("official doc", "official tool", "sample file", "unverified"), e["id"]
        assert e["rank"] in (1, 2, 3)
        assert isinstance(e["verified"], bool)
        assert e["mbps"] > 0
        if e["method"] == "published" and e["rank"] == 1 and e["maker"] == "ARRI":
            assert e["evidence"] == "official tool"
            assert e["verified"] == (e["id"] in ARRI_MATCHED)       # verified ONLY where ARRI's own tool (bin/verify-arri, data/vendor/arri-verification.json) gave the same number


def test_published_row_is_exact_and_verified_and_a_scaled_row_is_labelled_estimated():
    pub = calc.camera_rate({"label": "A", "entry": "apple-prores-422-hq-1080p2997"})
    assert pub["video_mbps"] == 220 and pub["method"] == "published" and pub["verified"] is True
    assert pub["GB_min"] == round(220 * 60 / 8 / 1000, 3) == 1.65                      # headline: GB per recorded minute
    est = calc.camera_rate({"label": "A", "entry": "apple-prores-422-hq-1080p2997", "w": 3840, "h": 2160, "fps": 25})
    assert est["method"] == "estimated" and est["verified"] is False
    assert est["video_mbps"] == pytest.approx(220 * 4 * 25 / 29.97, rel=1e-3)


def test_plan_totals_cards_minutes_space_and_offload_time():
    cams = [{"label": "A", "entry": "apple-prores-422-hq-1080p2997", "audio_ch": 2, "hours": 2}, {"label": "B", "entry": "apple-prores-422-1080p2997", "hours": 1}]
    p = calc.plan(cams, card_gb=512, copies=2, drive_mbs=400)
    a, b = p["cameras"]
    assert a["GB_min"] == pytest.approx((220 + 2 * 1.152) * 7.5 / 1000, abs=2e-3)
    assert p["total_GB_min"] == pytest.approx(a["GB_min"] + b["GB_min"], abs=2e-3)
    assert p["total_GB_hour"] == pytest.approx(p["total_GB_min"] * 60, abs=0.2)
    assert a["card_minutes"] == pytest.approx(512 * 0.95 / a["GB_min"], abs=0.2)             # "512 GB card = N min"
    assert p["total_GB_day"] == pytest.approx(a["GB_day"] + b["GB_day"], abs=0.1)
    assert p["space_needed_GB"] == pytest.approx(p["total_GB_day"] * 2, abs=0.1)
    assert p["offload_minutes_day"] == pytest.approx(p["total_GB_day"] * 1000 / 400 / 60, abs=0.1)


def test_unknown_or_unscalable_rows_are_refused_not_guessed(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        calc.camera_rate({"entry": "no-such-row"})
    d = tmp_path / "codecs"; d.mkdir()
    (d / "x.json").write_text(json.dumps({"library": "x", "version": 1, "entries": [{"id": "x1", "maker": "M", "codec": "FIXED", "w": 4096, "h": 2160, "fps": 24, "mbps": 1000,
                                                                                      "source": "https://example.invalid", "evidence": "official tool"}]}))
    monkeypatch.setattr(calc, "LIB_DIR", str(d)); calc._cache.update(mt=None, lib=None)
    assert calc.camera_rate({"entry": "x1"})["video_mbps"] == 1000
    with pytest.raises(ValueError):
        calc.camera_rate({"entry": "x1", "fps": 25})                                           # published for 24 only: no silent scaling
    calc._cache.update(mt=None, lib=None)


def test_settings_check_flags_mismatches_and_is_silent_when_everything_matches():
    assert "fps" not in calc.merge_expected({"codec": "ProRes 422 HQ"})                       # nothing is assumed: a frame rate is expected only when a level sets one
    exp = calc.merge_expected({"codec": "ProRes 422 HQ", "w": 3840, "h": 2160, "fps": 25})
    ok = {"fps": 25.0, "width": 3840, "height": 2160, "codec": "prores", "profile": "HQ", "audio": "pcm_s24le 2 ch", "timecode": "01:00:00:00"}
    assert calc.check_settings(ok, exp, "Cam B clip 012") == []
    bad = dict(ok, fps=23.976)
    assert calc.check_settings(bad, exp, "Cam B clip 012") == ["Cam B clip 012: 23.976 fps, expected 25"]
    bad2 = dict(ok, profile="LT", width=1920, height=1080)
    flags = calc.check_settings(bad2, calc.merge_expected({"codec": "ProRes 4444", "w": 3840, "h": 2160}), "Cam A clip 003")
    assert any("expected 3840x2160" in f for f in flags) and any("expected ProRes 4444" in f for f in flags)
    assert calc.check_settings(ok, None) == []                                                # nothing expected: nothing flagged


def test_measured_rate_from_offloaded_clips():
    r = calc.measured_rate([{"size": 1_650_000_000, "duration": 60.0}, {"size": 825_000_000, "duration": 30.0}, {"size": 5, "duration": None}])
    assert r["GB_min"] == pytest.approx(1.65, abs=1e-3) and r["minutes"] == 1.5


def test_web_rows_are_bundled_with_their_source_and_rank_and_usable_by_the_calculator():
    lib = calc.load()
    web = [e for e in lib["entries"] if e["id"].startswith("web-")]
    assert len(web) > 3000 and {"ARRI", "RED", "Apple"} <= {e["maker"] for e in web}
    assert {e["rank"] for e in web} <= {1, 2, 3} and all(e["source"] for e in web)
    r = calc.rate("ARRI ALEXA 35", "ProRes 4444", "4608x3164", 30)
    assert r["GB_min"] == pytest.approx(19.775, abs=1e-3) and r["rank"] == 1 and r["verified"] is False
    p = calc.plan([{"label": "A", "entry": r["id"], "hours": 1}], card_gb=1024)
    assert p["total_GB_min"] == pytest.approx(19.775, abs=1e-3) and p["cameras"][0]["card_minutes"] == pytest.approx(1024 * 0.95 / 19.775, abs=0.2)


def test_formats_carry_the_fields_that_tell_rows_apart_and_a_family_name_is_exact():
    """The calculator's list label is built from setting (3:1, Q5 ...) and size; formats() must hand them over (it once dropped them, so eight rows read the same)."""
    fm = calc.formats("Blackmagic Pocket Cinema Camera 6K Pro / 6K G2")
    braw = [e for e in fm if e["codec"] == "Blackmagic RAW" and e["w"] == 6144 and e["h"] == 3456]
    assert len(braw) == 8 and len({e["setting"] for e in braw}) == 8 and {"3:1", "5:1", "8:1", "12:1"} <= {e["setting"] for e in braw}
    assert all("resolution" in e and "setting" in e and "note" in e for e in fm)
    a35 = calc.formats("ARRI ALEXA 35")
    assert a35 and {e["family"] for e in a35} == {"ARRI ALEXA 35"}                       # not also the longer "ARRI ALEXA 35 Xtreme"
    assert {e["family"] for e in calc.formats("alexa 35")} >= {"ARRI ALEXA 35", "ARRI ALEXA 35 Xtreme"}      # a part of a name still finds everything
