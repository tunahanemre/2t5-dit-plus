"""File browser, backend (docs/BROWSER-API.md): GET /api/index/find (filters, sort, paging, facets, archives), GET /api/browser/cards and /api/browser/card/<id>/files.
A plain folder stands in for a drive; nothing outside the test folder is touched. Every route is read only and never opens a drive."""
import os, types
import pytest
from helpers_lite import lite, seed, tech
from dit import config, db, diskindex
import server
from test_ui2_index import drive_with, mk, run

FILES = {"A001/A001C001.mov": (b"1" * 4000, 1_700_000_000), "A001/A001C002.mov": (b"2" * 2000, 1_700_100_000), "A001/SOUND/S01T01.wav": (b"3" * 1500, 1_700_200_000),
         "A001/README.txt": (b"4" * 100, 1_700_300_000), "B/pic.jpg": (b"5" * 700, 1_700_400_000), "B/deep/more/x.mov": (b"6" * 9000, 1_700_500_000)}


@pytest.fixture
def idx(lite, monkeypatch):
    d, key, mnt = drive_with(lite.root, "CARD-ONE")
    monkeypatch.setattr(server, "IDX", d)
    mk(mnt, FILES)
    run(d, key)
    return d, key, mnt


def find(**q):
    return server._ixfind({k: str(v) for k, v in q.items()}, {}, None)


def test_find_lists_filters_sorts_and_pages(idx):
    d, key, mnt = idx
    r = find(drive=key)
    assert r["total"] == 6 and {x["name"] for x in r["rows"]} == {"A001C001.mov", "A001C002.mov", "S01T01.wav", "README.txt", "pic.jpg", "x.mov"}
    assert find(drive=key, path="A001")["total"] == 4 and find(drive=key, path="B/deep")["total"] == 1       # a folder is everything below it
    assert find(drive=key, path="A")["total"] == 0                                                          # "A" is not a prefix of the folder "A001"
    assert [x["name"] for x in find(drive=key, kind="video", sort="size", order="desc")["rows"]] == ["x.mov", "A001C001.mov", "A001C002.mov"]
    assert find(drive=key, kind="audio")["total"] == 1 and find(drive=key, kind="image")["total"] == 1 and find(drive=key, kind="doc")["total"] == 1
    assert [x["name"] for x in find(drive=key, ext="mov", sort="name")["rows"]] == ["A001C001.mov", "A001C002.mov", "x.mov"]
    assert find(drive=key, min_size=1500, max_size=4000)["total"] == 3
    assert find(drive=key, q="A001C001")["total"] == 1
    p1 = find(drive=key, sort="name", limit=4)
    p2 = find(drive=key, sort="name", limit=4, offset=4)
    assert p1["total"] == p2["total"] == 6 and len(p1["rows"]) == 4 and len(p2["rows"]) == 2 and not set(x["path"] for x in p1["rows"]) & set(x["path"] for x in p2["rows"])
    assert [x["name"] for x in find(drive=key, sort="mtime", order="desc", limit=2)["rows"]] == ["x.mov", "pic.jpg"]


def test_find_dates_are_local_days_and_bad_input_is_refused(idx):
    d, key, mnt = idx
    day = lambda t: __import__("time").strftime("%Y-%m-%d", __import__("time").localtime(t))
    assert find(drive=key, **{"from": day(1_700_400_000), "to": day(1_700_400_000)})["total"] >= 1          # the whole local day is inside
    assert find(drive=key, **{"from": day(1_700_600_000)})["total"] == 0
    for bad in ({"kind": "movie"}, {"ext": "m/ov"}, {"min_size": "-1"}, {"from": "yesterday"}, {"archive": "x"}):
        with pytest.raises(ValueError):
            find(drive=key, **bad)
    with pytest.raises(diskindex.BadPath):
        find(drive=key, path="../x")
    assert find(drive=key, q="!!!")["rows"] == []                                                          # a query with no word in it finds nothing, it does not error


def test_find_facets_count_what_choosing_a_chip_would_give(idx):
    d, key, mnt = idx
    f = find(drive=key)["facets"]
    assert {x["value"]: x["count"] for x in f["kind"]} == {"video": 3, "audio": 1, "image": 1, "doc": 1}
    assert {x["value"]: x["count"] for x in f["ext"]}["mov"] == 3
    g = find(drive=key, kind="video")["facets"]
    assert {x["value"]: x["count"] for x in g["kind"]}["audio"] == 1                                       # kind counts ignore the kind filter
    assert [x["value"] for x in g["ext"]] == ["mov"]                                                      # ext counts respect it
    assert find(drive=key, ext="wav")["total"] == 1 and {x["value"]: x["count"] for x in find(drive=key, ext="wav")["facets"]["kind"]} == {"audio": 1}


def test_find_covers_every_drive_and_archives_and_marks_offline_ones(lite, monkeypatch):
    d, key, mnt = drive_with(lite.root, "CARD-ONE")
    d2, key2, mnt2 = drive_with(lite.root, "CARD-TWO", ix=d)
    monkeypatch.setattr(server, "IDX", d)
    mk(mnt, {"A/one.mov": (b"1" * 1000, 1000)}); run(d, key)
    mk(mnt2, {"B/two.mov": (b"2" * 2000, 2000), "B/old.mov": (b"3" * 3000, 3000)}); run(d2, key2)
    os.remove(mnt2 + "/B/old.mov")
    run(d2, key2, mode="new_project", project="Alpha")                                                      # archive of CARD-TWO
    mk(mnt2, {"B/two.mov": (b"2" * 2000, 2000)}); run(d2, key2)
    d.gone(mnt)                                                                                            # CARD-ONE is not plugged in
    every = find()
    assert {x["name"] for x in every["rows"]} == {"one.mov", "two.mov"} and not any(x["archived"] for x in every["rows"])
    assert {x["name"]: x["attached"] for x in every["rows"]}["one.mov"] is False
    withA = find(include_archives="1")
    assert any(x["archived"] and x["archive_label"] for x in withA["rows"]) and withA["total"] > every["total"]
    aid = d.archives(key2)[0]["id"]
    only = find(archive=aid)
    assert only["total"] and all(x["archived"] and x["archive_id"] == aid for x in only["rows"]) and all("note" in x for x in only["rows"])
    assert find(archive=9999)["total"] == 0
    assert find(drive=key2, include_archives="1")["total"] == find(drive=key2)["total"] + only["total"]


def test_find_rows_carry_icon_facts_thumb_and_where_now_for_offloaded_clips(lite, monkeypatch):
    jid = seed(lite, [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0, codec="prores", w=3840, h=2160, fps=24)}])
    d, key, mnt = drive_with(lite.root, "SHOOT-A")
    monkeypatch.setattr(server, "IDX", d)
    with open(os.path.join(mnt, "A001_C001.mov"), "wb") as f:
        f.truncate(10_000_000)
    run(d, key)
    r = find(drive=key)["rows"][0]
    assert r["facts"]["codec"] == "prores" and r["thumb"].startswith("/api/thumb/%d/" % jid) and r["where_now"]["text"].startswith("On SHOOT-A") and r["icon"]["kind"] == "video"


def test_find_never_reads_a_drive(idx, monkeypatch):
    d, key, mnt = idx
    def boom(*a, **k): raise AssertionError("a drive was touched")
    for fn in ("scandir", "listdir", "stat", "walk"):
        monkeypatch.setattr(os, fn, boom, raising=False)
    # the index database itself is opened by sqlite3 (a C call), so find() must work with every os-level directory read disabled
    assert find(drive=key, kind="video")["total"] == 3


def test_copied_cards_list_and_files(lite, monkeypatch):
    jid = seed(lite, [{"rel": "CLIPS/A001_C001.mov", "size": 10_000_000, "tech": tech(4.0, codec="prores", w=3840, h=2160, fps=24)},
                      {"rel": "CLIPS/A001_C002.mov", "size": 5_000_000, "tech": tech(2.0)}], extra_files=[("MISC/VERSION.TXT", 12), ("CLIPS/A001_C001.XML", 300)])
    r = server._bwcards({}, {}, None)["cards"]
    assert len(r) == 1 and r[0]["job_id"] == jid and r[0]["name"] == "A001" and r[0]["project"] == "2026-11-TEST-R4" and r[0]["day_n"] == 1 and r[0]["camera"] == "Cam A" and r[0]["total_files"] == 4
    assert server._bwcards({"project": "999"}, {}, None)["cards"] == []
    f = server._bwcard(str(jid), {}, {}, None)
    assert f["card"]["name"] == "A001" and not f["capped"]
    rows = {x["path"]: x for x in f["files"]}
    assert set(rows) == {"CLIPS/A001_C001.mov", "CLIPS/A001_C002.mov", "MISC/VERSION.TXT", "CLIPS/A001_C001.XML"}
    c1 = rows["CLIPS/A001_C001.mov"]
    assert c1["name"] == "A001_C001.mov" and c1["size"] == 10_000_000 and c1["mtime"] == 0              # the seed stores 1000 ns: whole seconds, never a float
    assert c1["facts"]["codec"] == "prores" and c1["facts"]["resolution"] == "3840x2160" and c1["icon"]["kind"] == "video"
    assert {x["role"] for x in c1["copies"]} == {"A", "B"}
    assert rows["MISC/VERSION.TXT"]["facts"] is None and rows["MISC/VERSION.TXT"]["thumb"] is None
    assert server._bwcard("9999", {}, {}, None)[0] == 404


def test_the_new_routes_are_registered_and_read_only():
    src = open(os.path.join(os.path.dirname(__file__), "..", "server.py")).read()
    for path in ('"/api/index/find"', '"/api/browser/cards"', '"/api/browser/card/(\\\\d+)/files"'):
        assert '@route("GET", %s)' % path in src
    assert '@route("POST", "/api/index/find' not in src and '@route("POST", "/api/browser' not in src
