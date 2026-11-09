"""ensure_tree / claim_landing / strict mkdir on sandbox disk images (spec v2 sections 7 and 16): idempotent, never renames or empties, links and files refused, read-only reported,
a roll folder that already exists is never adopted. Images come from tests/helpers.py (Imgs); nothing real is touched."""
import os, sys, tempfile, time, copy
import pytest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: F401
from helpers import Imgs, SANDBOX, tree_listing
from dit import foldertree as ft, guard

PROJ = "2026-11-ACME-X"


@pytest.fixture
def img():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="ftens-", dir=SANDBOX)
    i = Imgs(os.path.join(root, "img"))
    yield i
    i.cleanup()
    import shutil
    shutil.rmtree(root, ignore_errors=True)


def drive(img, name="DRV_A", ro=False, fs="Journaled HFS+"):
    img.make(name, 48, fs)
    return img.attach(name, readonly=ro)


def dirs(root):
    out = set()
    for r, ds, _fs in os.walk(root):
        for d in ds:
            out.add(os.path.relpath(os.path.join(r, d), root))
    return out


def test_creates_the_17_folders_empty_and_a_second_run_creates_nothing(img):
    mp = drive(img)
    created, total = ft.ensure_tree(mp, "", ft.builtin_2t5(), PROJ)
    assert total == 17 and len(created) == 17
    d = {p for p in dirs(mp) if not p.startswith(".")}
    assert d == set(ft.fixed_paths(ft.builtin_2t5(), PROJ))                    # exactly the 17, nothing else
    assert all(not os.listdir(os.path.join(mp, p)) for p in d if not any(q.startswith(p + "/") for q in d))      # leaf folders are empty (and there are no files anywhere)
    before = tree_listing(mp)
    created2, _ = ft.ensure_tree(mp, "", ft.builtin_2t5(), PROJ)
    assert created2 == [] and {k: v for k, v in tree_listing(mp).items() if v is None} == {k: v for k, v in before.items() if v is None}


def test_a_drive_with_some_of_the_folders_keeps_them_exactly(img):
    mp = drive(img)
    os.makedirs(os.path.join(mp, PROJ, "00-ASSETs", "00-VIDEOs"))
    os.makedirs(os.path.join(mp, PROJ, "01-DOCs"))
    open(os.path.join(mp, PROJ, "01-DOCs", "keep.txt"), "w").write("mine")
    os.makedirs(os.path.join(mp, PROJ, "X-OLD"))
    os.makedirs(os.path.join(mp, PROJ, "03-exports"))                      # different case from 03-EXPORTs: on a case-insensitive drive it IS that folder
    created, _ = ft.ensure_tree(mp, "", ft.builtin_2t5(), PROJ)
    assert open(os.path.join(mp, PROJ, "01-DOCs", "keep.txt")).read() == "mine"
    assert os.path.isdir(os.path.join(mp, PROJ, "X-OLD"))
    names = os.listdir(os.path.join(mp, PROJ))
    assert "03-exports" in names and "03-EXPORTs" not in names              # existing case kept, not renamed, not duplicated
    assert len(names) == len({n.casefold() for n in names}) == 5            # four tree folders + X-OLD
    assert len(created) == 17 - 5                     # the project folder, 00-ASSETs, 00-VIDEOs, 01-DOCs and 03-EXPORTs were there already (03-exports in another case)
    assert all(os.path.isdir(os.path.join(mp, p)) for p in ft.fixed_paths(ft.builtin_2t5(), PROJ))


def test_a_system_prefix_is_walked_before_the_project(img):
    mp = drive(img)
    ft.ensure_tree(mp, "_DIT-OFFLOADS", ft.builtin_2t5(), PROJ)
    assert os.path.isdir(os.path.join(mp, "_DIT-OFFLOADS", PROJ, "03-EXPORTs"))


@pytest.mark.parametrize("where", ["prefix", "project", "mid", "leaf"])
def test_a_link_in_the_way_is_refused_never_followed(img, where, tmp_path):
    mp = drive(img)
    out = tmp_path / "elsewhere"; out.mkdir()
    prefix = "_DIT-OFFLOADS" if where == "prefix" else ""
    if where == "prefix":
        os.symlink(str(out), os.path.join(mp, "_DIT-OFFLOADS"))
    elif where == "project":
        os.symlink(str(out), os.path.join(mp, PROJ))
    elif where == "mid":
        os.makedirs(os.path.join(mp, PROJ))
        os.symlink(str(out), os.path.join(mp, PROJ, "00-ASSETs"))
    else:
        os.makedirs(os.path.join(mp, PROJ, "00-ASSETs"))
        os.symlink(str(out), os.path.join(mp, PROJ, "00-ASSETs", "03-GRAPHICs"))
    with pytest.raises(ft.TreeError, match="shortcut"):
        ft.ensure_tree(mp, prefix, ft.builtin_2t5(), PROJ)
    assert os.listdir(str(out)) == []                                          # nothing was created through the link


def test_a_root_that_is_a_link_is_refused(img, tmp_path):
    mp = drive(img)
    link = tmp_path / "lnk"
    os.symlink(mp, str(link))
    with pytest.raises(ft.TreeError):
        ft.ensure_tree(str(link), "", ft.builtin_2t5(), PROJ)


def test_a_file_in_the_way_is_named(img):
    mp = drive(img)
    os.makedirs(os.path.join(mp, PROJ))
    open(os.path.join(mp, PROJ, "01-DOCs"), "w").write("i am a file")
    with pytest.raises(ft.TreeError, match="is a file, not a folder"):
        ft.ensure_tree(mp, "", ft.builtin_2t5(), PROJ)


def test_a_read_only_drive_says_so_and_nothing_is_made(img):
    mp = drive(img, ro=True)
    with pytest.raises(ft.TreeError, match="read-only"):
        ft.ensure_tree(mp, "", ft.builtin_2t5(), PROJ)
    assert os.listdir(mp) == [] or all(n.startswith(".") for n in os.listdir(mp))


def test_an_invalid_tree_is_refused_on_use_before_any_folder(img):
    mp = drive(img)
    bad = copy.deepcopy(ft.builtin_2t5())
    bad["nodes"][0]["name"] = "../x"
    with pytest.raises(ft.TreeError):
        ft.ensure_tree(mp, "", bad, PROJ)
    hostile = {"v": 1, "nodes": [{"id": "a", "name": "ok", "role": None, "children": []}]}
    with pytest.raises(ft.TreeError, match="footage"):
        ft.ensure_tree(mp, "", hostile, PROJ)
    assert not os.path.exists(os.path.join(mp, PROJ))


def test_claim_landing_makes_the_roll_folder_and_never_adopts_an_existing_one(img):
    mp = drive(img)
    ft.ensure_tree(mp, "", ft.builtin_2t5(), PROJ)
    rel = PROJ + "/00-ASSETs/00-VIDEOs/D01-10-15OCT/D01-RV-BMD6K-R01"
    got, n = ft.claim_landing(mp, "", rel)
    assert got == rel and n == 1 and os.path.isdir(os.path.join(mp, rel))
    got2, n2 = ft.claim_landing(mp, "", rel)                                    # the same name again: the next free one, the first is left alone
    assert got2 == rel + "-2" and n2 == 2
    os.makedirs(os.path.join(mp, PROJ, "00-ASSETs", "00-VIDEOs", "D01-10-15OCT", "d01-rv-bmd6k-r02"))      # a foreign folder in different case
    got3, n3 = ft.claim_landing(mp, "", rel.replace("R01", "R02"))
    assert n3 == 2 and got3.endswith("R02-2")


def test_claim_landing_through_a_link_is_refused(img, tmp_path):
    mp = drive(img)
    out = tmp_path / "e"; out.mkdir()
    os.makedirs(os.path.join(mp, PROJ))
    os.symlink(str(out), os.path.join(mp, PROJ, "00-ASSETs"))
    with pytest.raises(ft.TreeError, match="shortcut"):
        ft.claim_landing(mp, "", PROJ + "/00-ASSETs/00-VIDEOs/D01-10-15OCT/D01-RV-A-R01")
    assert os.listdir(str(out)) == []


def test_strict_mkdirs_refuses_dotdot_and_separators(img):
    mp = drive(img)
    with pytest.raises(guard.GuardError):
        guard.safe_mkdirs(mp, "a/../b", strict=True)
    p = guard.safe_mkdirs(mp, "a/b/c", strict=True)
    assert os.path.isdir(p)


def test_destination_refusal_on_a_real_card_layout_and_the_card_device(img):
    card = drive(img, "CARD1", fs="ExFAT")
    os.makedirs(os.path.join(card, "PRIVATE", "M4ROOT"))
    assert "camera card" in ft.destination_refusal(card, "A")
    other = drive(img, "SRC", fs="ExFAT")
    assert "card being copied" in ft.destination_refusal(other, "A", source_path=other)
