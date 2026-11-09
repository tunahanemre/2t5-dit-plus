"""Slate reader (2026-11-08): parser rules, consensus, the write rules (only EMPTY fields, never over a typed value), the worker, BRAW wiring, dual-active merge,
and the measured detection / accuracy / false-fill numbers on synthetic clips (printed and handwritten-style, EN and TR, digital, upside-down tail, no slate)."""
import json, os, shutil, stat, subprocess, sys, threading, time
import pytest
from helpers_lite import lite, seed, tech
from dit import db, slate, slateparse as P, slatereader as R, meta, config, dual

FIX = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/slate-ocr/clips"
HAVE_VISION = os.path.exists("/usr/bin/swiftc") and sys.platform == "darwin"


# ---------------------------------------------------------------------------------------------------------------- parser (no OCR needed)
def W(t, x, y, w=0.06, h=0.03, l=0, c=1.0):
    return {"t": t, "x": x, "y": y, "w": w, "h": h, "l": l, "c": c}


def board(vals, flip=False):
    """OCR words of a classic board: labels top-left of each cell, the written value under it. flip=True: the same board seen upside down."""
    obs, line = [], 0
    for (label, key, x, y) in (("SCENE", "scene", 0.10, 0.20), ("TAKE", "take", 0.40, 0.20), ("SHOT", "shot", 0.70, 0.20), ("ROLL", "roll", 0.10, 0.55), ("CAMERA", "camera", 0.40, 0.55)):
        obs.append(W(label, x, y, 0.08, 0.03, line)); line += 1
        if key in vals:
            obs.append(W(vals[key], x + 0.07, y + 0.08, 0.07, 0.09, line)); line += 1
    if flip:
        obs = [W(o["t"], 1 - o["x"] - o["w"], 1 - o["y"] - o["h"], o["w"], o["h"], o["l"]) for o in obs]
    return obs


def test_labels_fold_turkish_letters_and_forgive_one_wrong_letter():
    for word, f in (("SAHNE", "scene"), ("Sahne:", "scene"), ("PLAN", "shot"), ("ÇEKİM", "take"), ("CEK", "take"), ("YÖNETMEN", "director"), ("TARİH", "date"), ("KAMERA", "camera"),
                    ("SC", "scene"), ("TK", "take"), ("CAM", "camera"), ("DOP", "dop"), ("DIRECTOR", "director"), ("SCENF", "scene"), ("DIRECTOP", "director")):
        assert P.label_of(word)[0] == f, word
    assert P.label_of("SC12") == ("scene", "12") and P.label_of("SCENE:12A") == ("scene", "12A") and P.label_of("TAKE#3") == ("take", "3")
    for not_a_label in ("SCENERY", "TAKEN", "PLANT", "CAMPING", "DATES", "HELLO", "12A", ""):
        assert P.label_of(not_a_label) is None, not_a_label


def test_value_rules_never_guess():
    assert P.fix_digits("take", "4") == ("4", False) and P.fix_digits("take", "l") == ("1", True) and P.fix_digits("take", "O3") == ("03", True)
    assert P.fix_digits("take", "A") == ("A", False)                       # a lettered take
    assert P.fix_digits("scene", "1O") == ("10", True) and P.fix_digits("scene", "12A") == ("12A", False) and P.fix_digits("scene", "73/74") == ("73/74", False)
    assert P.fix_digits("scene", "12B") == ("12B", False) and P.fix_digits("scene", "A12") == ("A12", False)       # a real letter is left alone
    assert P.fix_digits("scene", "73/")[0] is None                         # half a value (the 74 was lost) is not read
    for field, junk in (("scene", "HELLO"), ("scene", "THE"), ("take", "FOUR"), ("take", "1234"), ("shot", "AB"), ("scene", "")):
        assert P.fix_digits(field, junk)[0] is None, (field, junk)


def test_value_is_found_by_position_not_by_order():
    p = P.parse_frame(board({"scene": "12A", "take": "4", "shot": "3", "roll": "A003", "camera": "B"}))
    assert p["is_slate"] and {k: v["v"] for k, v in p["fields"].items()} == {"scene": "12A", "take": "4", "shot": "3", "roll": "A003", "camera": "B"}
    # a value written under a DIFFERENT label never moves to its neighbour
    p = P.parse_frame(board({"scene": "12A", "shot": "3"}))                # TAKE has no value written
    assert p["fields"]["scene"]["v"] == "12A" and p["fields"]["shot"]["v"] == "3" and "take" not in p["fields"]


def test_inline_glued_and_digital_slates():
    obs = [W("SCENE", 0.1, 0.1, 0.1, 0.05, 0), W("14", 0.25, 0.1, 0.05, 0.05, 0), W("TAKE", 0.1, 0.3, 0.08, 0.05, 1), W("5", 0.22, 0.3, 0.03, 0.05, 1), W("TC", 0.1, 0.8, 0.04, 0.05, 2), W("10:23:45:12", 0.16, 0.8, 0.2, 0.05, 2)]
    p = P.parse_frame(obs)
    assert p["is_slate"] and p["fields"]["scene"]["v"] == "14" and p["fields"]["take"]["v"] == "5" and p["tc"] == "10:23:45:12"
    p = P.parse_frame([W("SC12", 0.1, 0.1, 0.1, 0.05, 0), W("TK3", 0.4, 0.1, 0.1, 0.05, 1)])
    assert p["is_slate"] and p["fields"]["scene"]["v"] == "12" and p["fields"]["take"]["v"] == "3"


def test_a_board_read_the_wrong_way_up_is_not_a_slate_but_asks_for_the_flip():
    vals = {"scene": "12A", "take": "4", "shot": "3"}
    up = P.parse_frame(board(vals, flip=True))                             # values are ABOVE their labels now
    assert not up["is_slate"] and up["try_flip"]
    assert not any(k in up["fields"] for k in ("scene", "take", "shot")) or not up["is_slate"]


def test_text_that_is_not_a_slate_is_never_one():
    for words in (["TAKE", "YOUR", "TIME"], ["PLAN", "THE", "DATE"], ["SCENE", "OF", "THE", "CRIME"], ["ROLL", "CALL"], ["SAHNE", "ARKASI"], ["TAKE", "5"], ["CAM", "2"], ["SHOT", "3"]):
        obs = [W(w, 0.1 + 0.1 * i, 0.5, 0.08, 0.06, 0) for i, w in enumerate(words)]
        assert not P.parse_frame(obs)["is_slate"], words
    assert not P.parse_frame([])["is_slate"]


def test_scene_value_is_not_taken_from_the_neighbouring_cell():
    """The slate number under SLATE must not become the scene (real board, 'Black Thursday'): SLATE is a label that claims its own value."""
    obs = [W("SCENE", 0.26, 0.54, 0.075, 0.033, 0), W("SLATE", 0.417, 0.554, 0.067, 0.031, 1), W("TAKE", 0.57, 0.571, 0.059, 0.031, 2), W("365", 0.43, 0.62, 0.09, 0.15, 3), W("A", 0.59, 0.62, 0.04, 0.15, 4)]
    p = P.parse_frame(obs)
    assert "scene" not in p["fields"] and p["fields"]["take"]["v"] == "A"


def test_consensus_majority_and_disagreement():
    def read(vals, t=1.0):
        return {"t": t, "region": "head", "upside_down": False, "jpeg": b"x", "parsed": {"fields": {k: {"v": v, "conf": 0.9, "how": "below"} for k, v in vals.items()}, "score": 3.0, "families": 3, "is_slate": True}}
    f, best = R.consensus([read({"scene": "12A", "take": "4"}), read({"scene": "12A", "take": "4"}), read({"scene": "12A", "take": "1"})])
    assert f["scene"]["v"] == "12A" and f["scene"]["votes"] == 3 and f["take"]["v"] == "4" and f["take"]["votes"] == 2
    f, _ = R.consensus([read({"scene": "12A", "take": "4"}), read({"scene": "12A", "take": "1"})])
    assert "take" not in f and f["scene"]["v"] == "12A"                    # two readings, two answers: no value rather than a coin toss
    once = R.consensus([read({"scene": "7"})])[0]["scene"]["conf"]
    twice = R.consensus([read({"scene": "7"}), read({"scene": "7"})])[0]["scene"]["conf"]
    assert twice > once
    assert R.consensus([]) == (None, None) and R.consensus([read({"roll": "A1"})]) == (None, None)       # roll alone is not enough


# ---------------------------------------------------------------------------------------------------------------- real OCR on synthetic clips
@pytest.fixture(autouse=True)
def full_speed_reader(monkeypatch):
    """The reader is optional background work: in the app it runs niced and at macOS background QoS (taskpolicy -b) with a 70 s wall-clock budget per clip, so on a Mac that is busy (a full test
    run, an offload) it is starved, the budget runs out and it honestly reads nothing. That is right for the app and wrong for a test of WHAT it reads: here it runs at normal priority with a
    budget that cannot expire. Every assertion is unchanged (proved under 16 CPU burners: 2 of 5 runs failed with KeyError 'user' before this, 0 after)."""
    from dit import power
    monkeypatch.setattr(R, "NICE", [])
    monkeypatch.setattr(power, "bg", lambda argv: list(argv))
    monkeypatch.setattr(R, "BOARD_BUDGET_S", 3600.0)


@pytest.fixture(scope="module")
def clips():
    """The fixture clips, and the helper binaries built ONCE into a stable folder (every test below swaps config.STATE_DIR for a temp one, which would rebuild them each time)."""
    if not HAVE_VISION:
        pytest.skip("needs macOS Vision (swiftc)")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import make_slate_fixtures as M
    man = M.build(FIX)
    old, config.STATE_DIR = config.STATE_DIR, os.path.join(os.path.dirname(FIX), "tools-built")
    try:
        ocr, braw = R.tool("ocr"), R.tool("braw")
    finally:
        config.STATE_DIR = old
    if not ocr:
        pytest.skip("the OCR helper did not build")
    saved = {k: os.environ.get(k) for k in ("DIT_SLATE_OCR", "DIT_BRAW_FRAME")}
    os.environ["DIT_SLATE_OCR"] = ocr
    if braw:
        os.environ["DIT_BRAW_FRAME"] = braw
    yield man
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def test_detection_accuracy_and_no_false_fills(clips):
    """Measured on 16 synthetic clips: 13 with a slate (printed + handwritten-style, EN + TR, digital, upside-down tail, tilted and far, ProRes, 60 s), 3 without (one
    with decoy text on screen). Numbers are printed (-s)."""
    pos = hit = core = ok = wrong = neg = false = other = other_ok = 0
    per = []
    for name, truth in sorted(clips.items()):
        p = os.path.join(FIX, name)
        res = R.read_clip(p, meta.probe(p))
        got = {k: v["v"] for k, v in res["parsed"]["fields"].items()} if res else {}
        if truth is None:
            neg += 1
            false += 1 if res else 0
            per.append((name, "no slate", "FALSE FILL %s" % got if res else "nothing"))
            continue
        pos += 1
        hit += 1 if res else 0
        for f in ("scene", "shot", "take"):
            core += 1
            ok += got.get(f) == truth[f]
            wrong += got.get(f) not in (None, truth[f])
        for f in ("roll", "camera", "date"):
            if f in truth:
                other += 1
                other_ok += got.get(f) == truth[f]
        per.append((name, "hit" if res else "MISSED", "ok" if all(got.get(f) == truth[f] for f in ("scene", "shot", "take")) else str(got)))
    print("\nslate reader: detection %d/%d, scene/shot/take %d/%d correct (%d wrong), roll/camera/date %d/%d, false fills on %d no-slate clips: %d" % (hit, pos, ok, core, wrong, other_ok, other, neg, false))
    for r in per:
        print("  %-28s %-9s %s" % r)
    assert false == 0 and wrong == 0
    assert hit >= pos - 1 and ok >= core * 0.95


def _job_with(lite, names, user=None, tech_extra=None):
    """A seeded job whose verified copy (volA) holds the named fixture clips; returns (jid, root dir)."""
    root = os.path.join(lite.root, "volA", "P", "D01", "A001")
    os.makedirs(os.path.join(root, "CLIPS"), exist_ok=True)
    clips = []
    for i, n in enumerate(names):
        shutil.copy(os.path.join(FIX, n), os.path.join(root, "CLIPS", n))
        c = {"rel": "CLIPS/" + n, "size": os.path.getsize(os.path.join(root, "CLIPS", n)), "tech": {**tech(24.0, 25, 1280, 720), **((tech_extra or {}).get(n) or {})}}
        if user and n in user:
            c["user"] = user[n]
        clips.append(c)
    return seed(lite, clips), root


def meta_of(jid, rel):
    return json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, rel))["meta_json"])


def test_fills_empty_fields_marks_them_from_slate_and_keeps_the_frame(lite, clips):
    jid, root = _job_with(lite, ["en_marker.mp4", "tr_hand.mp4", "tail_upside_down.mp4"])
    w = R.Worker()
    w.do_job(jid, root)
    m = meta_of(jid, "CLIPS/en_marker.mp4")
    for f, v in (("scene", "12A"), ("shot", "3"), ("take", "4")):
        e = m["user"][f]
        assert e["v"] == v and e["src"] == "slate" and 0 < e["conf"] <= 1 and e["ts"] and e["by"] == 0
        assert slate.get(m, f) == v                                        # what the Clips row, reports and ALE read
    s = m["slate_read"]
    assert s["fields"]["roll"]["v"] == "A003" and s["fields"]["camera"]["v"] == "B" and s["fields"]["date"]["v"] == "08/11/2026"     # the extras are kept in the record
    assert "SCENE" in s["text"] and s["region"] == "head" and s["filled"] == ["scene", "shot", "take"] and s["conf"] > 0.5
    assert (s["scene"], s["shot"], s["take"]) == ("12A", "3", "4")                                  # flat copies for other readers (sound sync)
    assert s["clap_s"] == pytest.approx(5.5, abs=0.15) and s["clap_frame"] == pytest.approx(5.5 * 25, abs=4)   # the fixture claps when the board closes, at 5.5 s
    th = R.thumb_path(jid, s["thumb"])
    assert th and 2_000 < os.path.getsize(th) < 80_000 and open(th, "rb").read(2) == b"\xff\xd8"        # a small JPEG
    tr = meta_of(jid, "CLIPS/tr_hand.mp4")
    assert [tr["user"][f]["v"] for f in ("scene", "shot", "take")] == ["5B", "1", "3"]
    tail = meta_of(jid, "CLIPS/tail_upside_down.mp4")
    assert tail["slate_read"]["region"] == "tail" and tail["slate_read"]["upside_down"] and tail["user"]["scene"]["v"] == "8"
    assert {r["rel"]: r["found"] for r in db.q("SELECT rel, found FROM slate_scan")} == {"CLIPS/en_marker.mp4": 1, "CLIPS/tr_hand.mp4": 1, "CLIPS/tail_upside_down.mp4": 1}


def test_a_typed_value_is_never_overwritten_not_even_a_cleared_one(lite, clips):
    when = {"v": "99", "ts": "2026-11-08T09:00:00.000Z", "by": 1}
    user = {"en_marker.mp4": {"scene": when},                                                       # he typed a scene: it stays, shot and take still fill
            "tr_hand.mp4": {"scene": {"v": "", "ts": "2026-11-08T09:00:00.000Z", "by": 0}},       # he cleared a scene on purpose: that is his decision too
            "en_chalk.mp4": {}}
    jid, root = _job_with(lite, ["en_marker.mp4", "tr_hand.mp4", "en_chalk.mp4"], user=user, tech_extra={"en_chalk.mp4": {"scene": "FROM-FILE"}})
    R.Worker().do_job(jid, root)
    a = meta_of(jid, "CLIPS/en_marker.mp4")["user"]
    assert a["scene"] == when and a["shot"]["v"] == "3" and a["shot"]["src"] == "slate" and a["take"]["v"] == "4"
    b = meta_of(jid, "CLIPS/tr_hand.mp4")["user"]
    assert b["scene"]["v"] == "" and "src" not in b["scene"] and b["shot"]["v"] == "1"
    c = meta_of(jid, "CLIPS/en_chalk.mp4")
    assert "scene" not in c["user"] and slate.get(c, "scene", None) is None and c["user"]["shot"]["v"] == "2B"      # the camera file carries a scene: left to it (columns show the file's)


def test_editing_a_slate_value_removes_the_mark_and_a_reread_never_undoes_it(lite, clips):
    jid, root = _job_with(lite, ["en_marker.mp4"])
    w = R.Worker()
    w.do_job(jid, root)
    slate.set_fields(jid, "CLIPS/en_marker.mp4", {"take": "7"})            # he corrects the take
    m = meta_of(jid, "CLIPS/en_marker.mp4")
    assert m["user"]["take"]["v"] == "7" and "src" not in m["user"]["take"] and m["user"]["scene"]["src"] == "slate"
    w.do_job(jid, root, force=True)                                         # "read again" (force) must not touch what he typed
    m = meta_of(jid, "CLIPS/en_marker.mp4")
    assert m["user"]["take"]["v"] == "7" and "src" not in m["user"]["take"]


def test_no_slate_nothing_changes_and_no_noise(lite, clips):
    jid, root = _job_with(lite, ["no_slate_plain.mp4", "no_slate_decoys.mp4", "no_slate_single_words.mp4"])
    before = {r["rel"]: r["meta_json"] for r in db.q("SELECT rel, meta_json FROM clip")}
    alerts, events = db.q("SELECT id FROM alert"), db.q("SELECT id FROM event")
    R.Worker().do_job(jid, root)
    assert {r["rel"]: r["meta_json"] for r in db.q("SELECT rel, meta_json FROM clip")} == before          # byte for byte
    assert db.q("SELECT id FROM alert") == alerts and db.q("SELECT id FROM event") == events
    assert sorted(r["found"] for r in db.q("SELECT found FROM slate_scan")) == [0, 0, 0]
    assert not os.path.isdir(config.path("thumbs", str(jid))) or not [f for f in os.listdir(config.path("thumbs", str(jid))) if f.endswith("-slate.jpg")]


def test_a_clip_is_scanned_once(lite, clips):
    jid, root = _job_with(lite, ["en_marker.mp4"])
    calls = []
    w = R.Worker()
    real = R.read_clip
    R.read_clip = lambda *a, **k: (calls.append(a[0]), real(*a, **k))[1]
    try:
        w.do_job(jid, root); w.do_job(jid, root)
        assert len(calls) == 1
        w.do_job(jid, root, force=True)
        assert len(calls) == 2
    finally:
        R.read_clip = real


def test_the_worker_waits_while_an_offload_runs_and_the_setting_switches_it_off(lite, clips):
    jid, root = _job_with(lite, ["en_marker.mp4"])
    other = db.run("INSERT INTO job(project_id,day_id,state,created,algo) VALUES(?,?,?,?,?)", (lite.pid, lite.did, "running", db.now(), "xxh64"))
    old = R.BUSY_POLL
    R.BUSY_POLL = 0.1
    w = R.Worker()
    try:
        w.submit(jid, root)
        time.sleep(1.5)
        assert db.q("SELECT * FROM slate_scan") == []                       # a copy is running: nothing is read
        db.run("UPDATE job SET state='done' WHERE id=?", (other,))
        assert w.idle(60)
        assert len(db.q("SELECT * FROM slate_scan")) == 1
    finally:
        R.BUSY_POLL = old
        w.stop()
    db.set_setting("read_slates", False)
    seen = []
    R.WORKER.submit = lambda *a, **k: seen.append(a)
    try:
        R.schedule(jid, root)
        assert seen == []                                                   # setting off: not even queued
        db.set_setting("read_slates", True)
        R.schedule(jid, root)
        assert len(seen) == 1
    finally:
        del R.WORKER.submit


def test_setting_defaults_on():
    assert config.DEFAULTS["read_slates"] is True


def test_end_to_end_an_offload_reads_its_slates_after_the_copy_is_verified(w, clips):
    """A real offload (fake card + two drives as disk images): after the job is done the reader fills scene / shot / take of the clip that has a slate, leaves the
    clip that has none alone, never touches the card, and the copy's own checksums are unaffected."""
    from conftest import new_project, drive, plug
    from test_scenarios import reg, fin, dest
    from helpers import fill_sony_card, tree_hash
    db.set_setting("read_slates", True)
    new_project(w); a = drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    def fill(mp):
        fill_sony_card(mp, "4201234", 3, 300, 1)
        clipdir = os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP")
        shutil.copy(os.path.join(FIX, "en_marker.mp4"), os.path.join(clipdir, "C0001.MP4"))
        shutil.copy(os.path.join(FIX, "tr_hand.mp4"), os.path.join(clipdir, "C0002.MP4"))
    w.imgs.make("CAMA_A001", 64, "ExFAT"); w.imgs.prefill("CAMA_A001", fill)
    reg(w, "CAMA_A001")
    mp = plug(w, "CAMA_A001")
    j = fin(w)
    assert j["state"] == "done" and j["unsafe"] == 0
    assert R.WORKER.idle(180)
    base = "PRIVATE/M4ROOT/CLIP/"
    m1, m2, m3 = (meta_of(j["id"], base + n) for n in ("C0001.MP4", "C0002.MP4", "C0003.MP4"))
    assert [m1["user"][f]["v"] for f in ("scene", "shot", "take")] == ["12A", "3", "4"] and m1["user"]["scene"]["src"] == "slate"
    assert [m2["user"][f]["v"] for f in ("scene", "shot", "take")] == ["5B", "1", "3"]
    assert "user" not in m3 and "slate_read" not in m3                                  # the testsrc clip has no board: untouched
    assert {r["rel"].split("/")[-1]: r["found"] for r in db.q("SELECT rel, found FROM slate_scan")} == {"C0001.MP4": 1, "C0002.MP4": 1, "C0003.MP4": 0}
    assert db.one("SELECT state FROM job WHERE id=?", (j["id"],))["state"] == "done"
    assert dest(j["id"], "A")["mhl_ok"] == 1                                            # the verification is exactly what it was


# ---------------------------------------------------------------------------------------------------------------- BRAW wiring (the decoder is a stand-in here)
def test_braw_clip_goes_through_the_frame_tool(lite, clips, tmp_path, monkeypatch):
    """ffmpeg cannot decode BRAW: the reader calls tools/dit-braw-frame. The stand-in tool serves a slate frame for any frame number; the rest (OCR, parse, write) is the same."""
    from PIL import Image
    import io, struct as st
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import slate_fixtures as F
    img = F.board({"scene": "21", "shot": "4", "take": "2", "roll": "A009", "camera": "A"}, hand="marker", w=1280, h=720)
    buf = io.BytesIO(); img.convert("RGB").save(buf, "JPEG", quality=90)
    jpg = tmp_path / "slate.jpg"; jpg.write_bytes(buf.getvalue())
    stub = tmp_path / "fake-braw-frame"
    stub.write_text("#!%s\nimport sys, struct\nmode = sys.argv[3]\nif mode == 'info':\n    print('{\"frames\": 250, \"fps\": 25.0, \"w\": 4608, \"h\": 2592}')\nelse:\n"
                    "    d = open(%r, 'rb').read()\n    for _ in sys.argv[4].split(','):\n        sys.stdout.buffer.write(struct.pack('>I', len(d)) + d)\n" % (sys.executable, str(jpg)))
    stub.chmod(0o755)
    monkeypatch.setenv("DIT_BRAW_FRAME", str(stub))
    monkeypatch.setattr(R, "braw_lib", lambda: "/nonexistent-lib")
    root = os.path.join(lite.root, "volA", "P", "D01", "A001"); os.makedirs(os.path.join(root, "CLIPS"))
    open(os.path.join(root, "CLIPS", "A001_C001.braw"), "wb").write(b"not a real braw")
    jid = seed(lite, [{"rel": "CLIPS/A001_C001.braw", "size": 15, "tech": {"duration": 10.0, "fps": 25, "readable": True, "codec": "braw"}}])       # no 'width': exiftool may not give one
    R.Worker().do_job(jid, root)
    m = meta_of(jid, "CLIPS/A001_C001.braw")
    assert [m["user"][f]["v"] for f in ("scene", "shot", "take")] == ["21", "4", "2"] and m["user"]["scene"]["src"] == "slate" and m["slate_read"]["fields"]["roll"]["v"] == "A009"


@pytest.mark.skipif(not os.path.exists("/Applications/Blackmagic RAW/Blackmagic RAW SDK/Media/sample.braw"), reason="Blackmagic RAW SDK not installed")
def test_real_braw_frame_is_decoded_and_has_no_false_slate(lite, clips):
    """The SDK's own sample clip through the real decoder: a full frame comes out, and a landscape with no slate fills nothing."""
    exe = R.tool("braw")
    if not exe or not R.braw_lib():
        pytest.skip("BRAW helper did not build")
    sample = "/Applications/Blackmagic RAW/Blackmagic RAW SDK/Media/sample.braw"
    src = R.BrawSource(sample, {})
    assert src.n >= 1 and src.fps > 0
    fr = src.frames(0, 1)
    assert fr and fr[0][1][:2] == b"\xff\xd8" and len(fr[0][1]) > 50_000
    assert R.read_clip(sample, {}) is None


# ---------------------------------------------------------------------------------------------------------------- the other Mac
def test_peer_row_never_beats_a_value_typed_here_and_slate_never_beats_typed(lite):
    jid = seed(lite, [{"rel": "CLIPS/A.mov", "size": 1, "tech": tech(), "user": {"scene": {"v": "TYPED", "ts": "2026-11-08T09:00:00.000Z", "by": 1}}}])
    row = {"job_id": jid, "rel": "CLIPS/A.mov", "meta_json": json.dumps({"user": {"scene": {"v": "12A", "ts": "2026-11-08T10:00:00.000Z", "by": 0, "src": "slate", "conf": 0.9},     # NEWER, but read from a slate
                                                                          "take": {"v": "4", "ts": "2026-11-08T10:00:00.000Z", "by": 0, "src": "slate", "conf": 0.9}}})}
    dual._merge_clip_user(db.conn(), row)
    u = json.loads(row["meta_json"])["user"]
    assert u["scene"]["v"] == "TYPED" and u["take"]["v"] == "4"            # the typed scene survived the slate value; the empty take arrives
    row = {"job_id": jid, "rel": "CLIPS/A.mov", "meta_json": json.dumps({"user": {"scene": {"v": "NEWER-TYPED", "ts": "2026-11-08T11:00:00.000Z", "by": 0}}})}
    dual._merge_clip_user(db.conn(), row)
    assert json.loads(row["meta_json"])["user"]["scene"]["v"] == "NEWER-TYPED"      # a newer typed value from the author wins, as ever
    row = {"job_id": jid + 99, "rel": "x", "meta_json": json.dumps({"user": {"scene": {"v": "a", "ts": "1", "by": 0}}})}
    before = row["meta_json"]
    dual._merge_clip_user(db.conn(), row)
    assert row["meta_json"] == before                                       # no local row: untouched


def test_library_row_carries_the_slate_summary(lite):
    from dit import api
    jid = seed(lite, [{"rel": "CLIPS/A.mov", "size": 1, "tech": tech(), "meta": {"slate_read": {"thumb": "abc-slate.jpg", "region": "tail", "t": 21.5, "upside_down": True, "conf": 0.88, "filled": ["scene"],
                                                                                             "fields": {"scene": {"v": "8"}, "roll": {"v": "A001"}}, "text": "SCENE 8"}}}])
    row = [c for c in api.library() if c["job_id"] == jid][0]
    assert row["slate"]["region"] == "tail" and row["slate"]["fields"]["roll"] == "A001" and row["slate"]["upside_down"] and row["slate"]["thumb"] is True
    jid2 = seed(lite, [{"rel": "CLIPS/B.mov", "size": 1, "tech": tech()}], pname="2026-11-TEST-R5")
    assert [c for c in api.library() if c["job_id"] == jid2][0]["slate"] is None


def test_the_slate_reading_survives_a_new_probe(lite):
    """clipmeta.build rewrites the record from the file: the typed fields and the slate reading are carried over (also with the thumbnail cap reached)."""
    from dit import clipmeta
    root = os.path.join(lite.root, "volA", "P", "D01", "A001"); os.makedirs(os.path.join(root, "CLIPS"))
    src = os.path.join(root, "CLIPS", "A.mp4")
    subprocess.run([meta.tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=320x180:r=25", "-c:v", "libx264", src], check=True)
    jid = seed(lite, [{"rel": "CLIPS/A.mp4", "size": os.path.getsize(src), "tech": tech(), "user": {"scene": {"v": "7", "ts": "2026-11-08T09:00:00.000Z", "by": 0, "src": "slate", "conf": 0.9}},
                       "meta": {"slate_read": {"thumb": "x.jpg", "fields": {"scene": {"v": "7"}}}}}])
    db.run("UPDATE job_file SET src_hash='abc' WHERE job_id=?", (jid,))
    db.set_setting("thumb_cap_gb", 0)                                       # cap reached: no thumbnails are cut, the record must still keep what was there
    clipmeta.build(jid, root)
    m = meta_of(jid, "CLIPS/A.mp4")
    assert m["user"]["scene"]["src"] == "slate" and m["slate_read"]["fields"]["scene"]["v"] == "7"
