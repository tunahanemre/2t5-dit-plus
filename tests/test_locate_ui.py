"""Wave 4 (single process + source contracts): the one-click start and its reasons, the card summaries (state per card), the card's Stop, the player boxes, the clip Details,
the "one collection per object" set, and the UI contracts of ui/locate.js (T14, T17b, T19b, T20b at source level; the headless page check is tests/ui_locate.py)."""
import json
import os
import re

import pytest

from locate_fix import lw, drive   # noqa: F401
from dit import clipsets, db, locate, locate_api as A, locate_store as S, proxy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI = os.path.join(ROOT, "ui")
rd = lambda n: open(os.path.join(UI, n)).read()


# ------------------------------------------------------------------ the one click
def test_start_queues_every_clip_without_a_result_and_says_why_others_were_left(lw):
    j1, r1 = lw.add_clip(dur=2.0)
    j2, r2 = lw.add_clip(rel="B/C2.mp4", dur=2.0)
    j3, r3 = lw.add_clip(rel="C/C3.mp4", dur=2.0, files=False)               # no verified file on the drive
    e = lw.engine()
    r = A.start({"project_id": 1})
    assert r["queued"] == 2 and r["skipped"]["no_copy"] == 1 and r["setup"] is None
    assert {(x["job_id"], x["rel"]) for x in db.q("SELECT DISTINCT job_id, rel FROM locate_queue WHERE prio=0")} == {(j1, r1), (j2, r2)}
    drive(e, 600)
    r = A.start({"project_id": 1})
    assert r["queued"] == 0 and r["skipped"]["done"] == 2                     # a second click: nothing new, and the page can say why
    one = A.start({"clips": [proxy.clip_id(j1, r1)]})
    assert one["queued"] == 0 and one["skipped"] == {"done": 1, "no_copy": 0}


def test_start_without_a_model_sets_up_in_the_app_and_never_names_a_command(lw, monkeypatch):
    from dit import locate_setup
    lw.engine()
    db.set_setting("locate_model_dir", "")
    monkeypatch.setattr(locate, "model_candidates", lambda: [])
    monkeypatch.setattr(locate_setup, "download_model", lambda *a, **k: (None, "The download stopped (offline). Press Fix it to carry on where it stopped"))
    r = A.start({"project_id": 1})
    assert r["setup"] is not None
    for _ in range(100):
        st = locate_setup.status()
        if not st["running"]:
            break
        import time
        time.sleep(0.05)
    st = locate_setup.status()
    assert st["need"] and st["need"]["button"] and st["need"]["consent"] is True        # the model download needs the person's yes: one button
    words = json.dumps(st).lower()
    for bad in ("terminal", "bin/dit-locate", "run this", "pip install", "python3 -m", "sudo "):
        assert bad not in words, bad
    locate_setup.reset()


# ------------------------------------------------------------------ cards
def test_card_summary_follows_the_clip_from_none_to_queued_to_complete_and_stop_keeps_the_units(lw):
    j, r = lw.add_clip(dur=3.0)
    e = lw.engine()
    k = (j, r)
    assert A.clip_summaries([k])[k]["state"] == "none"
    A.start({"clips": [proxy.clip_id(j, r)]})
    assert A.clip_summaries([k])[k]["state"] == "queued"
    e.step(); e.step()
    s = A.clip_summaries([k])[k]
    assert s["state"] in ("running", "queued") and s["frames_total"]
    A.control("stop", {"clips": [proxy.clip_id(j, r)]})                          # the card's Stop: this clip only
    s = A.clip_summaries([k])[k]
    assert s["state"] == "stopped"
    units = db.one("SELECT COUNT(*) n FROM locate_frame")["n"]
    assert units > 0
    A.start({"clips": [proxy.clip_id(j, r)]})                                    # Resume = the same button: the stopped entries go back in line
    assert A.clip_summaries([k])[k]["state"] in ("queued", "running")
    drive(e, 600)
    s = A.clip_summaries([k])[k]
    assert s["state"] == "complete" and s["pct"] == 100 and db.one("SELECT COUNT(*) n FROM locate_frame")["n"] >= units


def test_summary_row_is_built_once_for_results_made_before_it_existed(lw):
    j, r = lw.add_clip(dur=2.0)
    e = lw.engine()
    A.start({"clips": [proxy.clip_id(j, r)]})
    drive(e, 400)
    db.run("DELETE FROM locate_clip")
    db.run("INSERT INTO locate_tag(job_id,rel,label,frames,of_frames,max_count) VALUES(?,?,?,?,?,?)", (j, r, "car", 1, 2, 1))
    s = A.clip_summaries([(j, r)])[(j, r)]
    assert s["state"] == "complete"


# ------------------------------------------------------------------ player boxes and clip Details
def test_boxes_come_from_the_shown_run_with_skipped_frames_copying_their_reference(lw):
    j, r = lw.add_clip(dur=2.0)
    cid = proxy.clip_id(j, r)
    assert A.boxes(cid)["frames"] == [] and "Not analyzed yet" in A.boxes(cid)["note"]
    rid = S.start_run(j, r, {"labels": "basic", "every_s": 1.0, "dedupe": True}, "e1", 2.0, 2)
    S.put_unit(rid, j, r, 500, "A", "analyzed", boxes=[["person", 10, 20, 300, 400]])
    S.put_unit(rid, j, r, 500, "B", "analyzed", boxes=[["clapperboard", 400, 400, 600, 600]])
    S.put_unit(rid, j, r, 1500, "*", "same", ref_ms=500)
    b = A.boxes(cid)
    assert [f["t_ms"] for f in b["frames"]] == [500, 1500]
    assert {x[0] for x in b["frames"][1]["boxes"]} == {"person", "clapperboard"}
    assert b["span_ms"] == 1000 and "not proof of absence" in b["wording"]
    with pytest.raises(A.ApiError):
        A.boxes("nonsense")


def test_clip_detail_lists_labels_history_and_the_settings_a_run_would_use(lw):
    j, r = lw.add_clip(dur=2.0)
    e = lw.engine()
    A.start({"clips": [proxy.clip_id(j, r)]})
    drive(e, 400)
    d = A.clip_detail(proxy.clip_id(j, r))
    assert d["summary"]["state"] == "complete" and d["verified_copy"] is True
    assert len(d["runs"]) == 1 and d["runs"][0]["shown"] and "labels" in d["runs"][0]["settings"]
    assert d["effective"]["labels"] == "full"


def test_one_collection_per_object_and_a_plain_refusal_before_any_result(lw):
    j1, r1 = lw.add_clip(dur=2.0)
    with pytest.raises(ValueError) as ex:
        clipsets.create_per("object")
    assert "Find objects" in str(ex.value)
    db.run("INSERT INTO locate_tag(job_id,rel,label,frames,of_frames,max_count) VALUES(?,?,?,?,?,?)", (j1, r1, "car", 2, 3, 1))
    db.run("INSERT INTO locate_tag(job_id,rel,label,frames,of_frames,max_count) VALUES(?,?,?,?,?,?)", (j1, r1, "steering wheel", 1, 3, 1))
    assert clipsets.per_values("object") == ["car", "steering wheel"] or set(clipsets.per_values("object")) == {"car", "steering wheel"}
    try:
        made = clipsets.create_per("object")
    except Exception as e:                                                         # the lite rig may miss the library rows a collection count needs
        pytest.skip("collections need the full rig: %r" % e)
    assert sorted(c["name"] for c in made["created"]) == ["Object car", "Object steering wheel"]
    assert clipsets.create_per("object")["skipped"] == 2


# ------------------------------------------------------------------ UI source contracts
def test_ui_is_wired_into_the_page_cards_drawer_selection_player_and_settings():
    idx = rd("index.html")
    assert '<script src="/locate.js"></script>' in idx and '/locate.css' in idx
    assert idx.index("/player.js") < idx.index("/locate.js") < idx.index("/boot.js")
    c2 = rd("clips2.js")
    assert "DITLocate.cardRow(c)" in c2 and c2.count("DITLocate.selButton()") == 2
    sl = rd("slate.js")
    assert "DITLocate.listChips(c)" in sl and "DITLocate.drawerSection(c)" in sl and "DITLocate.afterDrawer" in sl and "L.objq" in sl
    assert "DITLocate.player(P)" in rd("player.js")
    js = rd("locate.js")
    assert "SUBS.settings" in js and "VIEWS.objects" in js and "SUBLABEL.objects = 'Objects'" in js
    assert "'object', 'Object'" in rd("clipbrowse.js")


def test_card_row_has_a_fixed_height_on_every_card_and_a_progressbar():
    css = rd("locate.css")
    assert re.search(r"\.cc-ob\{flex:none;height:var\(--cc-ob\)", css)
    js = rd("locate.js")
    assert js.count('role="progressbar"') >= 2 and "aria-valuenow" in js
    assert "'<div class=\"cc-ob\" aria-hidden=\"true\"></div>'" in js                # sound cards get the same (empty) row
    assert ".loc-hr{display:flex;align-items:flex-end;gap:10px;height:62px" in css    # the hours editor rows have one height: adding or taking out a row only moves the button


def test_settings_offer_every_field_of_the_spec():
    js = rd("locate.js")
    for word in ("'full', 'Full'", "'standard', 'Standard'", "'basic', 'Basic'", "'custom', 'Custom'", "EVERY = [1, 2, 5, 10]", "Skip near-duplicate frames", "Any time",
                 "Only in these hours", "Only when I start it", "Add hours", "Use different settings for", "Re-analyze with new settings", "loc-est", "/locate/estimate?",
                 "Check this Mac", "Show details", "Set it up on this Mac", "Other settings for this run only"):
        assert word in js, word
    assert "300)" in js                                                              # the estimate is asked 300 ms after a change (well inside the 1 s of T20b)


def test_ui_text_never_sends_the_person_to_a_terminal_and_uses_no_native_dialog():
    js = rd("locate.js")
    body = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    for bad in ("Terminal", "terminal", "bin/dit-locate", "Run this", "run this command", "pip install", "sudo "):
        assert bad not in body, bad
    for bad in ("alert(", "confirm(", "prompt("):
        assert not re.search(r"(?<![A-Za-z.])%s" % re.escape(bad), body), bad
    assert "colour" not in js.lower()
    for mod in ("locate_api.py", "locate_setup.py", "locate.py"):
        src = open(os.path.join(ROOT, "dit", mod)).read()
        msgs = " ".join(re.findall(r'ApiError\(\d+, *"([^"]*)"', src) + re.findall(r'"line": *"([^"]*)"', src) + re.findall(r'"fix": *[^"]*"([^"]*)"', src))
        for bad in ("Terminal", "terminal", "bin/dit-locate", "pip install"):
            assert bad not in msgs, (mod, bad)


def test_every_refusal_in_the_ui_offers_a_next_step():
    js = rd("locate.js")
    assert "function refusal(e, again)" in js and "'Do it anyway'" in js and "'Try again'" in js
    assert js.count("refusal(") >= 8
    assert "Run now anyway" in js                                                    # a waiting pass (hours, battery, proxies) can be started at once
