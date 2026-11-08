"""Slate reader v2 (2026-11-08): cells, split handwriting, SLATE = shot, the vote and its refusals (wrong is worse than empty), board geometry. No OCR needed here:
the measured accuracy on real boards is tests/eval_slate_v2.py (see docs/SLATES.md)."""
import io
import pytest
from PIL import Image, ImageDraw
from dit import slateparse as P, slatereader as R, slateboard as B


def W(t, x, y, w=0.06, h=0.03, l=0, c=1.0):
    return {"t": t, "x": x, "y": y, "w": w, "h": h, "l": l, "c": c}


# ------------------------------------------------------------------------------------------------------ labels
def test_more_labels_slate_is_the_shot_only_without_a_shot_label():
    for word, f in (("PRISE", "take"), ("SZENE", "scene"), ("SET-UP", "shot"), ("SETUP", "shot"), ("TOMA", "take"), ("СЦЕНА", "scene"), ("КАДР", "shot"), ("ДУБЛЬ", "take"), ("REGIE", "director")):
        assert P.label_of(word)[0] == f, word
    # UK board: SCENE / SLATE / TAKE, SLATE 365 is the shot
    obs = [W("SCENE", 0.1, 0.5, 0.07, 0.03, 0), W("SLATE", 0.4, 0.5, 0.07, 0.03, 1), W("TAKE", 0.7, 0.5, 0.07, 0.03, 2),
           W("12", 0.1, 0.57, 0.1, 0.12, 3), W("365", 0.4, 0.57, 0.12, 0.12, 4), W("A", 0.7, 0.57, 0.08, 0.12, 5)]
    f = P.parse_frame(obs)["fields"]
    assert (f["scene"]["v"], f["shot"]["v"], f["take"]["v"]) == ("12", "365", "A")
    # a board with a real SHOT label: SLATE only keeps its own number away from scene / take
    obs = [W("SCENE", 0.1, 0.5, 0.07, 0.03, 0), W("SHOT", 0.3, 0.5, 0.07, 0.03, 1), W("SLATE", 0.5, 0.5, 0.07, 0.03, 2), W("TAKE", 0.7, 0.5, 0.07, 0.03, 3),
           W("12", 0.1, 0.57, 0.1, 0.12, 4), W("3", 0.3, 0.57, 0.1, 0.12, 5), W("365", 0.5, 0.57, 0.12, 0.12, 6), W("A", 0.7, 0.57, 0.08, 0.12, 7)]
    f = P.parse_frame(obs)["fields"]
    assert (f["scene"]["v"], f["shot"]["v"], f["take"]["v"]) == ("12", "3", "A")


def test_a_fraction_written_in_two_pieces_is_one_value_and_half_a_value_is_none():
    obs = [W("SCENE", 0.30, 0.20, 0.08, 0.03, 0), W("TAKE", 0.62, 0.20, 0.07, 0.03, 1), W("120/", 0.30, 0.26, 0.10, 0.1, 2), W("1", 0.41, 0.26, 0.03, 0.1, 2), W("1", 0.64, 0.26, 0.04, 0.1, 3)]
    f = P.parse_frame(obs)["fields"]
    assert f["scene"]["v"] == "120/1" and f["take"]["v"] == "1"
    obs = [W("SCENE", 0.30, 0.20, 0.08, 0.03, 0), W("TAKE", 0.62, 0.20, 0.07, 0.03, 1), W("73/", 0.30, 0.26, 0.10, 0.1, 2), W("A", 0.64, 0.26, 0.04, 0.1, 3)]
    f = P.parse_frame(obs)["fields"]
    assert "scene" not in f and f["take"]["v"] == "A"                          # 73/ with the rest unread is NOT scene 73


# ------------------------------------------------------------------------------------------------------ cells
def cell(i, rect, words, extra=()):
    return {"i": i, "rect": rect, "reads": [{"obs": words, "turn": 0}] + list(extra)}


def test_cell_value_is_the_rest_of_the_cell_below_the_label():
    cells = [cell(0, (0, 0, 400, 300), [W("SCENE", 0.05, 0.05, 0.3, 0.1, 0), W("73/74", 0.1, 0.35, 0.8, 0.5, 1)]),
             cell(1, (400, 0, 800, 300), [W("SLATE", 0.05, 0.05, 0.3, 0.1, 0), W("365", 0.1, 0.35, 0.8, 0.5, 1)]),
             cell(2, (800, 0, 1200, 300), [W("TAKE", 0.05, 0.05, 0.3, 0.1, 0), W("A", 0.3, 0.35, 0.4, 0.5, 1)])]
    p = P.parse_cells(cells)
    assert {k: v["v"] for k, v in p["fields"].items()} == {"scene": "73/74", "shot": "365", "take": "A"} and p["is_slate"]
    # scene written as two words in the cell
    cells[0] = cell(0, (0, 0, 400, 300), [W("SCENE", 0.05, 0.05, 0.3, 0.1, 0), W("73/", 0.1, 0.35, 0.4, 0.5, 1), W("74", 0.5, 0.45, 0.3, 0.4, 1)])
    assert P.parse_cells(cells)["fields"]["scene"]["v"] == "73/74"
    # the 74 was not read: half a value, nothing for scene (and nothing guessed for another field)
    cells[0] = cell(0, (0, 0, 400, 300), [W("SCENE", 0.05, 0.05, 0.3, 0.1, 0), W("73/", 0.1, 0.35, 0.4, 0.5, 1)])
    assert "scene" not in P.parse_cells(cells)["fields"]


def test_label_alone_in_its_cell_takes_the_cell_below_then_beside():
    cells = [cell(0, (0, 0, 400, 80), [W("SCENE", 0.05, 0.1, 0.3, 0.6, 0)]), cell(1, (400, 0, 800, 80), [W("TAKE", 0.05, 0.1, 0.3, 0.6, 0)]),
             cell(2, (0, 80, 400, 300), [W("12A", 0.2, 0.3, 0.5, 0.5, 0)]), cell(3, (400, 80, 800, 300), [W("4", 0.2, 0.3, 0.3, 0.5, 0)])]
    f = P.parse_cells(cells)["fields"]
    assert f["scene"]["v"] == "12A" and f["take"]["v"] == "4" and f["scene"]["how"] == "cell-below"


def test_a_vertical_label_is_found_from_the_turned_read():
    words = [W("5", 0.3, 0.3, 0.4, 0.4, 0)]
    turned = {"obs": [W("TAKE", 0.1, 0.4, 0.3, 0.2, 0)], "turn": 90}
    cells = [cell(0, (0, 0, 80, 300), words, [turned]), cell(1, (80, 0, 400, 300), [W("SCENE", 0.05, 0.05, 0.3, 0.1, 0), W("7", 0.4, 0.4, 0.2, 0.4, 1)])]
    f = P.parse_cells(cells)["fields"]
    assert f["take"]["v"] == "5" and f["scene"]["v"] == "7"


# ------------------------------------------------------------------------------------------------------ the vote
class FakeRun:
    def __init__(self, reads):
        self.reads, self.board, self.seen, self.hints, self.claps, self.frames = reads, [], [], [], {}, {}


def rd(t, fields, how="right", look="plain", conf=0.9, slate=True):
    p = {"fields": {k: {"v": v, "conf": conf, "how": how} for k, v in fields.items()}, "is_slate": slate, "families": 3, "labels": list(fields), "score": 1.0}
    return {"t": t, "region": "head", "upside_down": False, "parsed": p, "jpeg": b"x"}


def test_a_value_needs_two_readings_and_a_clear_majority():
    fill, maybe = R.decide(FakeRun([rd(1, {"scene": "12", "take": "3"}), rd(2, {"scene": "12", "take": "3"})]))
    assert {k: v["v"] for k, v in fill.items()} == {"scene": "12", "take": "3"}
    fill, maybe = R.decide(FakeRun([rd(1, {"scene": "12"})]))
    assert fill == {} and maybe["scene"][0]["v"] == "12"                      # one reading is never written
    fill, _ = R.decide(FakeRun([rd(1, {"take": "4"}), rd(2, {"take": "4"}), rd(3, {"take": "1"}), rd(4, {"take": "1"})]))
    assert fill == {}                                                          # a tie is not a majority
    fill, _ = R.decide(FakeRun([rd(i, {"take": "4"}) for i in range(3)] + [rd(9, {"take": "1"})]))
    assert fill["take"]["v"] == "4"
    fill, _ = R.decide(FakeRun([rd(1, {"take": "4"}, conf=0.3), rd(2, {"take": "4"}, conf=0.3)]))
    assert fill == {}                                                          # below the confidence threshold


def test_a_cut_off_value_backs_the_longer_one_but_is_not_a_rival():
    fill, _ = R.decide(FakeRun([rd(1, {"scene": "73/74"}), rd(2, {"scene": "73/74"}), rd(3, {"scene": "73"}), rd(4, {"scene": "73"})]))
    assert fill["scene"]["v"] == "73/74"
    fill, _ = R.decide(FakeRun([rd(1, {"scene": "73"}), rd(2, {"scene": "73"})]))
    assert fill["scene"]["v"] == "73"


def test_readings_that_are_not_a_slate_never_vote():
    fill, _ = R.decide(FakeRun([rd(1, {"scene": "9"}, slate=False), rd(2, {"scene": "9"}, slate=False)]))
    assert fill == {}


def test_seen_but_not_read_says_so_and_keeps_the_frame():
    run = FakeRun([])
    run.seen = [{"t": 1.0, "region": "head", "upside_down": False, "jpeg": b"f", "parsed": {"families": 4, "score": 0.0, "fields": {}, "labels": ["scene", "take"], "is_slate": False, "text": ""}}]
    res = R.finish(run, {"ocr_calls": 0}, {})
    assert res and res["unread"] and res["fill"] == {} and res["frame"]["jpeg"] == b"f"
    assert R.finish(FakeRun([]), {}, {}) is None                              # nothing slate-like: no result at all


# ------------------------------------------------------------------------------------------------------ geometry
def test_perspective_straightens_a_tilted_board():
    img = Image.new("RGB", (800, 600), (30, 30, 30))
    quad = [(200, 150), (620, 110), (650, 420), (180, 470)]
    d = ImageDraw.Draw(img)
    d.polygon(quad, fill=(240, 240, 240))
    d.polygon([(200, 150), (410, 130), (415, 300), (190, 310)], fill=(255, 0, 0))                    # a red patch at the top-left of the board
    out = B.straighten(img, quad, grow=1.0, out_w=1200)
    assert out is not None and out.size[0] >= 1200 and out.size[0] > out.size[1]
    w, h = out.size
    r, g, b = out.getpixel((int(w * 0.1), int(h * 0.1)))
    assert r > 200 and g < 80                                                                         # top-left of the straightened board is the red patch
    r, g, b = out.getpixel((int(w * 0.9), int(h * 0.9)))
    assert r > 200 and g > 200                                                                        # bottom-right is board white


def test_grid_lines_become_cells_and_no_grid_gives_none():
    img = Image.new("L", (1600, 1000), 235)
    d = ImageDraw.Draw(img)
    for y in (300, 600):
        d.line([(40, y), (1560, y)], fill=20, width=6)
    d.line([(560, 40), (560, 300)], fill=20, width=6)
    d.line([(1040, 40), (1040, 300)], fill=20, width=6)
    cells = B.grid_cells(img)
    assert len(cells) >= 5
    assert any(abs(c[0] - 560) < 40 and c[1] < 60 for c in cells) or any(abs(c[2] - 560) < 40 and c[1] < 60 for c in cells)
    assert B.grid_cells(Image.new("L", (1600, 1000), 235)) == []


def test_virtual_cells_run_from_a_label_to_the_next_label_right_and_below():
    obs = [W("SCENE", 0.10, 0.20, 0.08, 0.03), W("TAKE", 0.50, 0.20, 0.07, 0.03), W("DATE", 0.10, 0.70, 0.07, 0.03)]
    cs = B.virtual_cells(obs, (1000, 1000))
    sc = min(cs, key=lambda c: c[0])
    assert sc[0] < 100 and 480 <= sc[2] <= 500 and 690 <= sc[3] <= 700                  # SCENE: to the TAKE label, down to the DATE label


def test_roi_surrounds_the_labels():
    obs = [W("SCENE", 0.30, 0.40, 0.08, 0.03), W("TAKE", 0.60, 0.40, 0.07, 0.03), W("noise", 0.0, 0.0, 0.1, 0.1)]
    r = B.roi_from_obs(obs)
    assert r[0] < 0.30 and r[2] > 0.67 and r[1] < 0.40 and r[3] > 0.43 + 0.05
    assert B.roi_from_obs([W("hello", 0.1, 0.1)]) is None
