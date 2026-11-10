"""Run by tests/test_image_hygiene.py in a subprocess (the name does not match test_*.py, so a normal run never collects it): attaches a disk image and then FAILS."""
from conftest import card, plug
from helpers import wait_for


def test_attach_then_fail(w):
    n = card(w, "HYG_CARD"); plug(w, n)
    assert w.imgs.attached, "the image is attached"
    assert False, "this test fails on purpose"
