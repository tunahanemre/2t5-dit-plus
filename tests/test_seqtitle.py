"""Camera sequence warning: the card-title sequence per cinema camera per project (dit/seqtitle.py + dit/gaps.py)."""
import pytest
from helpers_lite import lite
from test_gaps import Proj
from dit import db, gaps, seqtitle, safetyreport, reports


def arri(n=1):
    return ["A%03dC001_261107_R1AB.mov" % n]


def card(pr, title, cam="Cam A", uuid=None, names=None, n=None):
    n = n if n is not None else int("".join(c for c in title if c.isdigit()) or 1)
    return pr.job(cam, title, names or arri(n), uuid=uuid)


def seq(pr, cam="Cam A"):
    gaps.bump()
    return next(c for c in gaps.compute(pr.pid)["cameras"] if c["label"] == cam)


def test_missing_title_between_two_cards_is_one_warning_with_plain_words(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("A001", "A002", "A004"):
        card(pr, t)
    c = seq(pr)
    assert c["title_check"] == "checked" and len(c["title_gaps"]) == 1
    g = c["title_gaps"][0]
    assert g["text"] == "Cam A: card A003 is missing between A002 and A004. A card may not have been offloaded."
    assert (g["from"], g["to"], g["count"]) == ("A003", "A003", 1) and set(g["touches_cards"]) == {"A002", "A004"} and g["open_keys"] and not g["explained"]


def test_continuous_titles_and_first_card_never_warn(lite):
    pr = Proj(lite, "RED", "Komodo")
    card(pr, "A001", names=["A001_C001_0818AB.R3D"])
    assert seq(pr)["title_gaps"] == []                                        # the very first card only sets the baseline
    for t in ("A002", "A003", "A004"):
        card(pr, t, names=["%s_C001_0818AB.R3D" % t])
    assert seq(pr)["title_gaps"] == []


def test_blackmagic_reel_titles_are_checked_too(lite):
    pr = Proj(lite, "Blackmagic", "URSA")
    card(pr, "A001", names=["A001_11071200_C001.braw"])
    card(pr, "A003", names=["A003_11071300_C001.braw"])
    assert [g["from"] for g in seq(pr)["title_gaps"]] == ["A002"]


def test_a_new_reel_restarting_its_clip_counter_is_normal(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    pr.job("Cam A", "A001", ["A001C001_261107_R1AB.mov", "A001C002_261107_R1AB.mov", "A001C007_261107_R1AB.mov"])      # a clip hole inside the card is a CLIP matter, not this check
    pr.job("Cam A", "A002", ["A002C001_261107_R1AB.mov"])                    # clips restart at C001 on the new reel
    assert seq(pr)["title_gaps"] == []


def test_a_late_card_heals_the_gap_by_itself(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("A001", "A002", "A004"):
        card(pr, t)
    assert len(seq(pr)["title_gaps"]) == 1
    card(pr, "A003")                                                          # offloaded out of order: nothing is missing any more
    assert seq(pr)["title_gaps"] == []


def test_reused_card_after_clearance_comes_back_with_the_next_reel(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    card(pr, "A001", uuid="CARD-1")
    card(pr, "A002", uuid="CARD-2")
    card(pr, "A003", uuid="CARD-1")                                           # cleared, formatted in the camera, reused: same volume, next reel
    card(pr, "A004", uuid="CARD-2")
    assert seq(pr)["title_gaps"] == []


def test_same_card_offloaded_twice_is_not_a_repeat(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    card(pr, "A001", uuid="CARD-1")
    card(pr, "A002", uuid="CARD-2")
    card(pr, "A002", uuid="CARD-2")
    assert seq(pr)["title_gaps"] == []


def test_repeated_title_on_another_card_and_a_counter_reset_warn_once_each(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("A001", "A002", "A003"):
        card(pr, t)
    card(pr, "A002", uuid="OTHER-CARD", n=2)
    g = seq(pr)["title_gaps"]
    assert len(g) == 1 and "A002 appeared again on a different card" in g[0]["text"]
    pr2 = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("A001", "A002", "A003"):
        card(pr2, t)
    for t in ("A001", "A002"):                                                # the camera was reset: A001 again, then A002 again
        card(pr2, t, uuid="RESET-" + t)
    r = seq(pr2)["title_gaps"]
    assert len(r) == 1 and "A001 appeared again" in r[0]["text"]              # one warning for the reset, the run after it is a new baseline


def test_counter_going_backwards_warns(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    card(pr, "A005")
    card(pr, "A002")
    g = seq(pr)["title_gaps"]
    assert len(g) == 1 and "went backwards" in g[0]["text"]


def test_mixed_project_only_the_cinema_camera_is_checked(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("A001", "A002", "A004"):
        card(pr, t)
    pr.brand, pr.model = "GoPro", "HERO12"
    for t in ("Untitled", "Untitled", "Untitled"):
        pr.job("Cam G", t, ["DCIM/100GOPRO/GX010001.MP4"], uuid="G-%d" % pr.t)
    for t in ("G001", "G002", "G004"):                                       # a GoPro whose cards were renamed in sequence is STILL never checked
        pr.job("Cam G2", t, ["DCIM/100GOPRO/GX0100%02d.MP4" % pr.t], uuid="R-" + t)
    pr.brand, pr.model = "Canon", "EOS 5D Mark IV"
    for t in ("EOS_DIGITAL", "EOS_DIGITAL"):
        pr.job("Cam D", t, ["DCIM/100CANON/IMG_%04d.JPG" % pr.t], uuid="D-%d" % pr.t)
    for t in ("A001", "A003"):                                               # a DSLR renamed to reel-like titles: never checked either
        pr.job("Cam D2", t, ["DCIM/100CANON/MVI_%04d.MP4" % pr.t], uuid="D2-" + t)
    gaps.bump()
    cams = {c["label"]: c for c in gaps.compute(pr.pid)["cameras"]}
    assert len(cams["Cam A"]["title_gaps"]) == 1
    for other in ("Cam G", "Cam G2", "Cam D", "Cam D2"):
        assert cams[other]["title_gaps"] == [] and cams[other]["title_check"].startswith("skipped"), other


def test_nonsequential_titles_and_unknown_camera_are_skipped_silently(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("Untitled", "NO NAME", "Card x"):
        pr.job("Cam A", t, ["A001C001_261107_R1AB.mov"], uuid="U-" + t)
    pr.job(None, "A009", ["A009C001_261107_R1AB.mov"], uuid="NOCAM")
    assert seq(pr)["title_gaps"] == [] and seqtitle.parse_title("EOS_DIGITAL") is None and seqtitle.parse_title("CAM-B-004")["n"] == 4


def test_each_project_has_its_own_baseline_and_report(lite):
    p1 = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("A001", "A003"):
        card(p1, t)
    p2 = Proj(lite, "ARRI", "Alexa Mini")
    card(p2, "A001")                                                         # a new project starts at A001 again: normal
    assert len(seq(p1)["title_gaps"]) == 1 and seq(p2)["title_gaps"] == []
    assert safetyreport.sequence_section(p2.pid) is None and safetyreport.sequence_section(p1.pid)["paras"][0].startswith("Unexplained: Cam A: card A002 is missing")


def _open_one(lite):
    pr = Proj(lite, "ARRI", "Alexa Mini")
    for t in ("A001", "A002", "A004"):
        card(pr, t)
    return pr, seq(pr)["title_gaps"][0]


def test_explain_needs_a_reason_on_every_route_and_keeps_who_when_what(lite):
    pr, g = _open_one(lite)
    for bad in ("", "  ", "ab", None):
        with pytest.raises(ValueError, match="reason required"):
            gaps.explain(pr.pid, "Cam A", "title", g["keys"], "A003", "The maintainer", bad)
    assert seq(pr)["title_gaps"][0]["open_keys"]                             # still open after every refusal
    gaps.explain(pr.pid, "Cam A", "title", g["keys"], "A003", "The maintainer", "camera counter reset")
    ex = seq(pr)["title_gaps"][0]["explained"]
    assert ex["who"] == "The maintainer" and ex["note"] == "camera counter reset" and ex["ts"]
    sec = safetyreport.sequence_section(pr.pid)
    assert "0 unexplained, 1 explained" in sec["h"] and "Explained by the maintainer" in sec["paras"][0] and "camera counter reset" in sec["paras"][0]


def test_unexplained_warning_never_expires(lite):
    pr, g = _open_one(lite)
    db.run("UPDATE shoot_day SET status='closed' WHERE project_id=?", (pr.pid,))           # day close
    gaps.reset()                                                                           # a restart: nothing in memory, everything re-read from the database
    assert seq(pr)["title_gaps"][0]["open_keys"] == g["open_keys"] and gaps.compute(pr.pid)["totals"]["open"] >= 1
    assert safetyreport.sequence_section(pr.pid)["paras"][0].startswith("Unexplained:")


def test_card_report_and_day_report_carry_the_break(lite):
    pr, g = _open_one(lite)
    jid = db.one("SELECT id FROM job WHERE project_id=? AND card_label='A004'", (pr.pid,))["id"]
    sec = safetyreport.section(jid)
    assert any(p.startswith("Unexplained: Cam A: card A003 is missing") for p in sec["paras"]) and "1 card sequence break" in dict(sec["kv"])["Clip and reel gaps"]
    assert any("A003" in p for p in safetyreport.sequence_section(pr.pid)["paras"]) and reports._seq_sections(pr.pid)
    gaps.explain(pr.pid, "Cam A", "title", g["keys"], "A003", "The maintainer", "card not offloaded yet")
    assert any(p.startswith("Cam A: card A003 is missing") and "Explained by the maintainer" in p and "card not offloaded yet" in p for p in safetyreport.section(jid)["paras"])


def test_clearance_panel_lists_the_break_with_kind_title(lite):
    """The card drawer reads gap_info.open: a sequence break touching the card is there as kind 'title' and counts in the summary."""
    from dit import clearance

    class Hub:
        vols, here, running = {}, True, {}

        def source_is_job_card(self, job, need_known=True):
            return False
    pr, g = _open_one(lite)
    jid = db.one("SELECT id FROM job WHERE project_id=? AND card_label='A004'", (pr.pid,))["id"]
    c = clearance.compute(Hub(), jid)
    op = [o for o in c["gap_info"]["open"] if o["kind"] == "title"]
    assert len(op) == 1 and "A003 is missing" in op[0]["text"] and "1 card sequence break" in c["gap_info"]["summary"]
    assert any(w["id"].startswith("gap.titles:") for w in c["warnings"])
