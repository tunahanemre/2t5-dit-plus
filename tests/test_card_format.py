"""Format a CAMERA CARD, only when the owner turned it on (feat/card-format-optin, 2026-11-10).
Requirement: camera cards are formatted on the camera; a setting can allow it in the app.

The switch `card_format_allowed` is OFF by default and then a card is refused exactly as before. With it ON a drive whose STORED role is Camera card is formatted only when every gate holds:
2 checksum-verified copies of every clip on 2 different backup drives, the offload done and safe, no copy running, nothing new on the card, not protected, not boot/internal, never Off limits.
Sandbox only: the fake card and the fake backup drives are disk images (the rig of test_format_drive.py). No real card, no real drive, no mounted volume this test did not create."""
import os
import types
import pytest
from format_rig import FIXED_MTIME_NS
from helpers import tree_hash
from dit import audit, choice, config, db, notify, driveformat as df
from test_format_drive import rig, ev, codes, refused_first, uniq  # noqa: F401
from test_format_routes import Web  # noqa: F401

RELS = ["clips/c0001.mov", "clips/c0002.mov", "clips/c0003.mov"]


def make_card(rig, rels=RELS, on=True, role="card", copies=("A", "B")):
    """A card image with files, a done job whose source is that card, and verified copies on two prepared backup drives."""
    name = uniq("CD")
    mp = rig.drive(name, prepare=False, fill=lambda m: [rig.put(m, r, 1000) for r in rels])
    v = rig.vol(mp)
    uuid = df.read_facts(v)["volume_uuid"]
    if role:
        choice.remember({**v, "volume_uuid": uuid}, role)
    pid = (db.one("SELECT id FROM project WHERE name=?", ("2026-11-FMT-TEST",)) or {}).get("id") or rig.project()
    jid = rig.job(pid, "done", "CARD1")
    db.run("UPDATE job SET source_uuid=?, source_path=?, source_name=? WHERE id=?", (uuid, mp, name, jid))
    drives = {}
    for r in copies:
        b = rig.drive(uniq("B" + r))
        rig.copy(jid, r, b, rels, put=False)
        drives[r] = b
    if on:
        db.set_setting("card_format_allowed", True)
    return types.SimpleNamespace(mp=mp, name=name, uuid=uuid, jid=jid, pid=pid, drives=drives, rels=list(rels))


def listing(rig, mp):
    return rig.tree_listing(mp)


# ---- the switch --------------------------------------------------------------------------------------------------------------------------------
def test_the_switch_is_off_by_default_and_a_bool(rig):
    assert config.DEFAULTS["card_format_allowed"] is False
    assert db.get_setting("card_format_allowed") is False and df.card_format_on() is False


def test_switch_off_a_cleared_card_is_refused_exactly_as_before(rig):
    c = make_card(rig, on=False)
    res = ev(rig, c.mp)
    first = codes(res)[0]
    assert first.startswith("card_") or first in ("not_eligible",), codes(res)
    assert res.get("card_mode") is False and res.get("card") is None
    before = tree_hash(c.mp)
    pub = rig.review(c.mp)
    assert pub["state"] == "refused" and pub["token"] is None and pub["choices"] is None
    assert rig.erase_calls == [] and tree_hash(c.mp) == before
    names = [e["drive"] for e in rig.fmt.eligible(refresh=True)]
    assert c.mp not in [e["mount"] for e in rig.fmt.eligible(refresh=True)] and c.name not in names           # no Format item for a card


def test_every_refusal_names_the_gate_and_the_next_step(rig):
    c = make_card(rig, on=False)
    h = ev(rig, c.mp)["hits"][0]                                          # a card image has no camera tells: not_eligible, worded for a stored Camera card
    assert "Allow formatting camera cards in the app" in h["text"] and h["fix"] == {"label": "Open Drives", "go": "drives"}      # switch off: how to allow it
    db.set_setting("card_format_allowed", True)
    _one_copy(rig, c)
    res = ev(rig, c.mp)
    h = next(x for x in res["hits"] if x["code"] == "card_copies")
    assert "second backup drive" in h["text"] and "copy this card again" in h["text"] and h["fix"]["go"] == "offload"
    assert h["short"][0]["copies"] == 1 and h["short"][0]["rel"] in c.rels                       # the clips are named, with how many copies each has


def test_the_switch_can_be_turned_off_and_on_at_any_time(rig):
    c = make_card(rig)
    assert ev(rig, c.mp)["hits"] == []
    for want in (False, True, False, True):
        db.set_setting("card_format_allowed", want)
        assert df.card_format_on() is want and (ev(rig, c.mp)["hits"] == []) is want


def test_a_string_or_missing_value_is_off(rig, monkeypatch):
    c = make_card(rig, on=False)
    for bad in ("true", 1, "on", None):
        db.set_setting("card_format_allowed", bad)
        assert df.card_format_on() is False
        assert ev(rig, c.mp).get("card_mode") is False


def test_switch_on_but_role_is_not_card_is_refused(rig):
    for role in ("ignore", "off_limits"):
        c = make_card(rig, role=role)
        assert codes(ev(rig, c.mp)) and not ev(rig, c.mp)["card_mode"], role
        assert rig.review(c.mp)["state"] == "refused"
    c = make_card(rig, role=None)                                           # nobody said it is a card
    assert codes(ev(rig, c.mp))[0] == "not_eligible"
    assert rig.erase_calls == []


# ---- the gates, each on its own --------------------------------------------------------------------------------------------------------------
def test_a_cleared_card_has_no_refusal_and_is_offered(rig):
    c = make_card(rig)
    res = ev(rig, c.mp)
    assert res["hits"] == [] and res["card_mode"] is True
    card = res["card"]
    assert card["clips"] == 3 and card["jobs"] == [c.jid] and len(card["drives"]) == 2 and card["uuid"] == c.uuid
    shown = [e for e in rig.fmt.eligible(refresh=True) if e["mount"] == c.mp]
    assert shown and shown[0]["format"] == "show"


def _no_job(rig, c):
    db.run("UPDATE job SET source_uuid=NULL WHERE id=?", (c.jid,))


def _job_waiting(rig, c):
    db.run("UPDATE job SET state='waiting' WHERE id=?", (c.jid,))


def _job_unsafe(rig, c):
    db.run("UPDATE job SET unsafe=1 WHERE id=?", (c.jid,))


def _job_running(rig, c):
    db.run("UPDATE job SET state='running' WHERE id=?", (c.jid,))


def _one_copy(rig, c):
    db.run("DELETE FROM job_file_dest WHERE job_id=? AND role='B'", (c.jid,))


def _unverified(rig, c):
    db.run("UPDATE job_file_dest SET state='pending' WHERE job_id=? AND role='B' AND rel=?", (c.jid, c.rels[1]))


def _no_checksum(rig, c):
    db.run("UPDATE job_file_dest SET hash=NULL WHERE job_id=? AND role='A' AND rel=?", (c.jid, c.rels[0]))


def _hash_differs(rig, c):
    db.run("UPDATE job_file SET src_hash='deadbeef' WHERE job_id=? AND rel=?", (c.jid, c.rels[2]))


def _same_drive(rig, c):
    d = db.one("SELECT drive_id FROM job_dest WHERE job_id=? AND role='A'", (c.jid,))["drive_id"]
    db.run("UPDATE job_dest SET drive_id=? WHERE job_id=? AND role='B'", (d, c.jid))


def _copy_erased(rig, c):
    df.flip_copies(df.read_facts(rig.vol(c.drives["B"])), "formatted", "Tester Ann", "t/1")


def _role_d_only(rig, c):
    db.run("UPDATE job_dest SET role='D' WHERE job_id=? AND role='B'", (c.jid,))
    db.run("UPDATE job_file_dest SET role='D' WHERE job_id=? AND role='B'", (c.jid,))


def _reverify_failed(rig, c):
    db.run("UPDATE job_dest SET reason='re-verify found 1 file changed' WHERE job_id=? AND role='B'", (c.jid,))


GATES = [("card_never_copied", _no_job), ("card_job_not_done", _job_waiting), ("card_job_not_done", _job_unsafe), ("card_copy_running", _job_running),
         ("card_copies", _one_copy), ("card_copies", _unverified), ("card_copies", _no_checksum), ("card_copies", _hash_differs), ("card_copies", _same_drive),
         ("card_copies", _copy_erased), ("card_copies", _role_d_only), ("card_copies", _reverify_failed)]


@pytest.mark.parametrize("code,mutate", GATES, ids=[m.__name__ for _, m in GATES])
def test_each_gate_alone_refuses(rig, code, mutate):
    c = make_card(rig)
    assert ev(rig, c.mp)["hits"] == []
    mutate(rig, c)
    res = ev(rig, c.mp)
    assert code in codes(res), codes(res)
    h = next(x for x in res["hits"] if x["code"] == code)
    assert len(h["text"]) > 60 and (code == "card_copy_running" or h["text"].rstrip(". ").lower().count(",") >= 1 or "first" in h["text"]), h["text"]      # never a bare no: it says what to do
    assert code == "card_copy_running" or h["fix"]["go"] in ("offload", "drives"), h
    before = tree_hash(c.mp)
    pub = rig.review(c.mp)
    assert pub["state"] == "refused" and pub["token"] is None and pub["choices"] is None, pub["state"]
    with pytest.raises(df.FormatError):
        rig.fmt.arm({"session": pub["session"], "token": "x.1.y", "name": uniq(), "fs": "ExFAT", "who": "Ann Lee", "project": "P1", "typed": "x", "ticks": []})
    assert rig.erase_calls == [] and tree_hash(c.mp) == before
    shown = [e for e in rig.fmt.eligible(refresh=True) if e["mount"] == c.mp]
    assert not shown or shown[0]["format"] == "disabled"                  # the button is never drawn enabled


def test_something_new_on_the_card_refuses_at_review(rig):
    c = make_card(rig)
    rig.put(c.mp, "clips/c0004.mov", 500)                                  # shot after the offload
    res = ev(rig, c.mp, with_index=True)
    assert "card_new_files" in codes(res)
    pub = rig.review(c.mp)
    assert pub["state"] == "refused" and "card_new_files" in [r["code"] for r in pub["refusals"]]
    assert rig.erase_calls == []


def test_a_changed_clip_counts_as_new(rig):
    c = make_card(rig)
    rig.put(c.mp, c.rels[0], 2000)                                         # same name, other size
    assert "card_new_files" in codes(ev(rig, c.mp, with_index=True))


def test_off_limits_never_get_past_the_first_gate(rig, monkeypatch):
    c = make_card(rig)
    monkeypatch.setattr(config, "OFF_LIMITS_VOLUMES", (c.name.lower(),))
    assert "card_off_limits" in codes(ev(rig, c.mp))
    assert rig.review(c.mp)["state"] == "refused" and rig.erase_calls == []
    # a drive named in the launch-file list, and a card with no volume ID: the gates answer before they read anything
    monkeypatch.setattr(config, "OFF_LIMITS_VOLUMES", ("privx",))
    f = {"volume_name": "PRIVX", "name": "PRIVX", "mount": "/nonexistent-mount", "volume_uuid": "X", "serial": None}
    perm, wait, info = df.card_gates(types.SimpleNamespace(hub=types.SimpleNamespace(running={})), f, {"name": "PRIVX"}, {"role": "card"}, live=True)
    assert [h["code"] for h in perm] == ["card_off_limits"] and info["jobs"] == []
    f2 = {**f, "volume_name": "CARD9", "name": "CARD9", "volume_uuid": None}
    perm, wait, info = df.card_gates(types.SimpleNamespace(hub=types.SimpleNamespace(running={})), f2, {"name": "CARD9"}, {"role": "card"}, live=True)
    assert [h["code"] for h in perm] == ["card_id"]
    row = {"role": "off_limits"}
    perm, wait, info = df.card_gates(types.SimpleNamespace(hub=types.SimpleNamespace(running={})), {**f, "volume_name": "CARD9", "name": "CARD9"}, {"name": "CARD9"}, row, live=True)
    assert [h["code"] for h in perm] == ["card_off_limits"]


def test_protected_boot_and_internal_still_refuse_a_card(rig, monkeypatch):
    c = make_card(rig)
    f = df.read_facts(rig.vol(c.mp))
    monkeypatch.setattr(df, "PROTECTED_UUIDS", frozenset(df.PROTECTED_UUIDS) | {c.uuid.upper()})
    assert "protected_uuid" in codes(ev(rig, c.mp))
    pub = rig.review(c.mp)
    assert pub["state"] == "refused" and rig.erase_calls == []
    monkeypatch.setattr(df, "PROTECTED_UUIDS", frozenset())
    monkeypatch.setattr(df, "PROTECTED_NAMES", [c.name])
    assert any(x in codes(ev(rig, c.mp)) for x in ("protected_name", "sentinel", "protected_uuid"))
    monkeypatch.setattr(df, "PROTECTED_NAMES", [])
    monkeypatch.setattr(df, "_boot_disks", lambda: set(f["wholes"]))
    assert "boot_internal" in codes(ev(rig, c.mp))
    assert rig.erase_calls == []


def test_a_dit_backup_drive_marker_on_a_card_role_is_refused(rig):
    c = make_card(rig)
    rig.put(c.mp, config.DRIVE_SENTINEL, 10)
    assert "sentinel" in codes(ev(rig, c.mp))


# ---- the whole flow: review -> arm -> run, the audit rows, Telegram ---------------------------------------------------------------------------
def test_a_cleared_card_is_formatted_audited_and_announced(rig):
    c = make_card(rig)
    pub = rig.review(c.mp)
    assert pub["state"] == "ready", pub["refusals"]
    assert pub["review"]["card"]["clips"] == 3 and "3 clips" in pub["review"]["verdict"]["text"]
    assert [x["id"] for x in pub["ticks"]] == ["card_clips"] and c.name in pub["ticks"][0]["text"] and "3 clips" in pub["ticks"][0]["text"]
    assert [x["id"] for x in pub["choices"]["formats"] if x["enabled"]] == ["ExFAT"]                      # cameras read exFAT, not HFS+ or APFS
    assert pub["choices"]["project_guess"]
    new = uniq("CN")
    with pytest.raises(df.FormatError) as e:                                                              # the second step: the box must be ticked
        rig.arm(pub, new, "ExFAT", ticks=[])
    assert e.value.code == "ticks"
    with pytest.raises(df.FormatError):                                                                   # and the name typed
        rig.arm(pub, new, "ExFAT", typed="nope")
    armed = rig.arm(pub, new, "ExFAT")
    done = rig.go(pub, armed)
    assert done["state"] == "done", (done["message"], done["result"], done["refusals"])
    assert done["result"]["erased"] is True and len(rig.erase_calls) == 1
    # the card is empty and exFAT, its role survives under the new name and volume ID
    mount = done["new_mount"] or done["result"].get("new_mount")
    assert mount and os.path.isdir(mount)
    assert [n for n in os.listdir(mount) if not n.startswith(".")] == []
    row = choice.find({"name": new, "volume_uuid": df.read_facts({"mount": mount, "name": new})["volume_uuid"], "mount": mount})
    assert row and row["role"] == "card" and row["name"] == new
    # the two copies on the backup drives are untouched and not flipped
    assert db.one("SELECT COUNT(*) n FROM copy_erased")["n"] == 0
    for b in c.drives.values():
        assert os.path.isdir(b)
    # the audit rows
    rows = [a for a in rig.audit_actions() if a["a"] == "card_format"]
    assert [r["phase"] for r in rows] == ["started", "done"]
    for r in rows:
        assert r["volume"] == c.name and r["uuid"] == c.uuid and r["clips"] == 3 and r["who"] == "Tester Ann" and r["jobs"] == [c.jid] and r["card_label"] == ["CARD1"]
        assert len(r["copy_drives"]) == 2 and all(n.startswith("B") for n in r["copy_drives"]) and r["host"]
    # one alert row. Telegram carries only completions and big fails by default (notify.tg_tier: 'card_formatted' is bell-only), so the row is 'off' for Telegram here and is sent only in the 'everything' mode
    al = db.q("SELECT * FROM alert WHERE kind='card_formatted'")
    assert notify.tg_tier("card_formatted", "warn") == "bell" and notify.wants_telegram("card_formatted", "warn", "everything")
    assert len(al) == 1 and al[0]["tg_state"] == "off" and c.name in al[0]["text"] and "3 clips" in al[0]["text"] and "Tester Ann" in al[0]["text"]
    assert not db.q("SELECT 1 FROM alert WHERE kind='drive_formatted'")


@pytest.mark.parametrize("what", ["switch", "copy", "newfile", "job"])
def test_the_gates_are_checked_again_at_erase_time(rig, what):
    """Review and arm were fine; then something changed. Nothing is erased, and the page says why."""
    c = make_card(rig)
    pub = rig.review(c.mp)
    assert pub["state"] == "ready", (what, pub["refusals"])
    armed = rig.arm(pub, uniq("CN"), "ExFAT")
    if what == "switch":
        db.set_setting("card_format_allowed", False)
    elif what == "copy":
        _one_copy(rig, c)
    elif what == "newfile":
        db.run("DELETE FROM job_file WHERE job_id=? AND rel=?", (c.jid, c.rels[2]))      # the card is read-only by now (the busy probe put it back so): a clip the offload no longer covers
    else:
        _job_waiting(rig, c)
    before = tree_hash(c.mp)
    done = rig.go(pub, armed)
    assert done["state"] == "failed" and done["result"]["erased"] is False, (what, done)
    assert rig.erase_calls == [] and tree_hash(c.mp) == before, what
    assert not [a for a in rig.audit_actions() if a["a"] == "card_format"]


def test_the_gates_run_once_more_right_before_diskutil(rig, monkeypatch):
    """The last check sits inside the erase start hook: even if every earlier check passed, a gate that fails then stops the erase."""
    c = make_card(rig)
    pub = rig.review(c.mp)
    armed = rig.arm(pub, uniq("CN"), "ExFAT")
    real = df.card_gates
    calls = []

    def flaky(ctx, f, v, row, live):
        calls.append(live)
        if len(calls) >= 2 and live:                                     # the 1st live call is the check before the archive, the next one is inside the start hook
            return [df.hit("card_copies", 2)], [], {}
        return real(ctx, f, v, row, live)
    monkeypatch.setattr(df, "card_gates", flaky)
    done = rig.go(pub, armed)
    assert done["state"] == "failed" and done["result"]["erased"] is False and rig.erase_calls and len(calls) >= 2
    assert not [a for a in rig.audit_actions() if a["a"] == "card_format"]                    # no "started" row was written: nothing was erased
    assert sorted(os.listdir(os.path.join(c.mp, "clips"))) == sorted(os.path.basename(r) for r in c.rels)


# ---- the routes: window only ------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def web(rig, monkeypatch):
    wb = Web(rig, monkeypatch)
    yield wb
    wb.close()


def test_the_switch_route_is_the_persons_window_only(web):
    import server
    assert "card_format_allowed" in server.OWNER_SETTINGS
    s, r = web.call("POST", "/api/settings", {"card_format_allowed": True}, port=web.ro_port)
    assert s == 403 and db.get_setting("card_format_allowed", False) is False                         # the read-only tailnet listener
    for hdr in ({"X-DIT-Agent": "dit"}, {"Authorization": "Bearer abc"}):
        s, r = web.call("POST", "/api/settings", {"card_format_allowed": True}, headers=hdr)
        assert s in (401, 403) and db.get_setting("card_format_allowed", False) is False, (hdr, s, r)
    s, r = web.call("POST", "/api/settings", {"card_format_allowed": True}, headers={"X-Forwarded-For": "100.64.0.9"})
    assert s == 403 and db.get_setting("card_format_allowed", False) is False                         # a forwarded request
    s, r = web.call("POST", "/api/settings", {"card_format_allowed": "yes"})
    assert s == 400 and db.get_setting("card_format_allowed", False) is False
    s, r = web.call("POST", "/api/settings", {"card_format_allowed": True}, cookie=False)
    assert s == 403 and db.get_setting("card_format_allowed", False) is False                         # no page cookie
    s, r = web.call("POST", "/api/settings", {"card_format_allowed": True})
    assert s == 200 and db.get_setting("card_format_allowed", False) is True
    assert [a for a in web.rig.audit_actions() if a["a"] == "card_format_switch" and a["on"] is True]
    s, r = web.call("POST", "/api/settings", {"card_format_allowed": False})
    assert s == 200 and db.get_setting("card_format_allowed", False) is False


def test_format_routes_refuse_an_agent_and_the_tailnet_for_a_card(web):
    c = make_card(web.rig)
    for hdr in ({"X-DIT-Agent": "dit"}, {"Authorization": "Bearer abc"}):
        s, r = web.call("POST", "/api/drive/format/review", {"drive": c.mp}, headers=hdr)
        assert s == 403, (hdr, s, r)
    s, r = web.call("POST", "/api/drive/format/review", {"drive": c.mp}, port=web.ro_port)
    assert s == 403
    assert web.rig.erase_calls == []


def test_switch_off_the_api_refuses_a_card_with_a_clear_message(web):
    c = make_card(web.rig, on=False)
    s, r = web.call("POST", "/api/drive/format/review", {"drive": c.mp})
    assert s == 200 and r["state"] == "refused" and r["refusals"][0]["code"] in ("not_eligible",) and "camera" in r["message"].lower() and "Allow formatting camera cards" in r["message"]
    s, r = web.call("GET", "/api/drive/format/eligible")
    assert s == 200 and c.mp not in [d["mount"] for d in r["drives"]]
    assert web.rig.erase_calls == []


def test_the_whole_card_flow_over_http(web):
    c = make_card(web.rig)
    s, r = web.call("POST", "/api/drive/format/review", {"drive": c.mp})
    assert s == 200
    sid = r["session"]
    from helpers import wait_for
    r = wait_for(lambda: (lambda x: x[1] if x[1]["state"] in ("ready", "refused") else None)(web.call("GET", "/api/drive/format/review?session=" + sid)), 90, what="review")
    assert r["state"] == "ready" and r["review"]["card"]["clips"] == 3, r.get("refusals")
    s, a = web.call("POST", "/api/drive/format/arm", {"session": sid, "token": r["token"], "name": uniq("CN"), "fs": "ExFAT", "project": "Proj", "who": "Ann Lee", "typed": c.name, "ticks": ["card_clips"]})
    assert s == 200 and a["state"] == "armed"
    import time
    time.sleep(a["go_after_ms"] / 1000 + 0.1)
    s, e = web.call("POST", "/api/drive/format/run", {"session": sid, "armed_id": a["armed_id"]})
    assert s == 200
    st = wait_for(lambda: (lambda x: x[1] if x[1]["state"] in ("done", "failed") else None)(web.call("GET", "/api/drive/format/status?session=" + sid)), 120, what="end")
    assert st["state"] == "done"
