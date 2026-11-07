"""Round 4 group 8: destination path wildcards."""
import pytest
from dit import wildcards as W

CTX = {"project": "2026-11-TEST", "day": 3, "date": "2026-11-07", "camera": "CamA", "operator": "Ayse", "roll": "A004", "card": "A001", "volume": "CARD_A001", "now": 1794000000}


def test_job_level_tokens():
    p, miss = W.resolve("{project}/{day}_{date}/{camera}/{bin}/{folder_structure}", CTX)
    assert p == "2026-11-TEST/D03_2026-11-07/CamA/A001" and miss == []             # folder_structure adds nothing: the card's folders are always kept
    assert W.resolve("{volume}/{roll}", CTX)[0] == "CARD_A001/A004"
    p, _ = W.resolve("{submission_date}-{submission_time}", CTX)
    assert len(p) == 15 and p[4] == "-"
    assert W.resolve("{bin}", {**CTX, "card": None})[0] == "CARD_A001"              # bin = card label, else the volume


def test_values_are_path_safe():
    p, _ = W.resolve("{project}/{operator}", {**CTX, "operator": "../../etc/pas\\swd:*"})
    assert ".." not in p.split("/") and p.count("/") == 1 and "\\" not in p and ":" not in p
    assert W.resolve("a//b/./c", CTX)[0] == "a/b/c"
    assert W.validate("/abs/path") and W.validate("a/../b") and W.validate("{nope}") and W.validate("") and not W.validate("{project}/{camera}")


def test_clip_tokens_need_one_shared_value_and_never_block():
    metas = [{"technical": {"scene": "12", "reel": "A004"}}, {"technical": {"scene": "12", "reel": "A004"}}]
    assert W.resolve("{project}/{scene}/{reel}", CTX, metas)[0] == "2026-11-TEST/12/A004"
    p, miss = W.resolve("{project}/{scene}/{take}", CTX, metas)                    # take: nobody has it; the offload goes on with a plain placeholder
    assert p == "2026-11-TEST/12/no-take" and miss == ["{take}: no clip carries it"]
    mixed = [{"technical": {"scene": "12"}}, {"technical": {"scene": "13"}}, {"technical": {}}]
    p, miss = W.resolve("{scene}", CTX, mixed)
    assert p == "no-scene" and "varies" in miss[0]
    # typed slate fields count too
    typed = [{"user": {"scene": {"v": "7", "ts": "1", "by": 0}}}]
    assert W.resolve("{scene}", CTX, typed)[0] == "7"


def test_describe_gives_the_n_of_m_line():
    metas = [{"technical": {"scene": "12"}}, {"technical": {}}, {"technical": {"scene": "12"}}]
    rows = {r["token"]: r for r in W.describe(CTX, metas)}
    assert rows["scene"]["have"] == 2 and rows["scene"]["of"] == 3 and rows["scene"]["example"] == ""        # not everyone has it: no single value
    assert rows["project"]["example"] == "2026-11-TEST" and rows["camera"]["group"] == "job" and rows["take"]["have"] == 0
