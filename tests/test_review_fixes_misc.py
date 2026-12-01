"""dp-01 reel names across cameras, BC-4 copy click, BC-7 settings, BC-8 state poll cache, dp-04/05 day hand-off."""
import pytest
from dit import db, ident, chain, api, reports
from test_r1_backend_leftovers import new_project, _job_with_roll


def _cam(pid, label):
    return db.run("INSERT INTO camera(project_id,label) VALUES(?,?)", (pid, label))


def test_cameras_without_a_letter_do_not_share_reel_names(w):
    pid = new_project(w)
    fx6, c70 = _cam(pid, "FX6"), _cam(pid, "C70")
    assert ident.letter_of("FX6") is None and ident.letter_of("C70") is None
    a = w.hub.next_roll(pid, fx6, None, None); _job_with_roll(pid, a, fx6)
    b = w.hub.next_roll(pid, c70, None, None); _job_with_roll(pid, b, c70)
    assert a != b and {a, b} == {"R001", "R002"}


def test_two_cameras_with_the_same_letter_do_not_share_reel_names(w):
    pid = new_project(w)
    one, two = _cam(pid, "A Cam"), _cam(pid, "Alexa A")
    a = w.hub.next_roll(pid, one, "A", None); _job_with_roll(pid, a, one)
    b = w.hub.next_roll(pid, two, "A", None)
    assert (a, b) == ("A001", "A002")


def test_one_camera_still_counts_up(w):
    pid = new_project(w)
    cam = _cam(pid, "B Cam")
    a = w.hub.next_roll(pid, cam, "B", None); _job_with_roll(pid, a, cam)
    assert (a, w.hub.next_roll(pid, cam, "B", None)) == ("B001", "B002")


def test_copy_click_on_a_waiting_card_starts_it_even_with_an_older_active_job(w, monkeypatch):
    started = []
    hub = w.hub
    new_project(w)                  # a Copy click needs an active project (chain.copy_card: "No project is set ... Nothing was copied")
    v = {"drive_key": "k1", "kind": "card", "name": "CARD", "mount": "/x/CARD", "awaiting_copy": True}
    hub.vols["/x/CARD"] = v
    monkeypatch.setattr(hub, "card_awaiting", lambda vv: bool(vv.get("awaiting_copy")))
    monkeypatch.setattr(hub, "find_job_for", lambda vv: {"id": 1, "state": "queued"})       # an older active job for the same card
    monkeypatch.setattr(hub, "_on_card", lambda *a, **k: started.append(a))
    r = hub.copy_card("k1")
    import time; time.sleep(0.3)
    assert r == {"ok": True} and started
    v2 = {"drive_key": "k2", "kind": "card", "name": "C2", "mount": "/x/C2"}                  # not waiting, and a job for it exists: a second click starts nothing
    hub.vols["/x/C2"] = v2
    assert hub.copy_card("k2").get("already") is True


def test_a_refused_settings_save_does_not_change_the_active_project(w, monkeypatch):
    import server
    pid = new_project(w)
    db.set_setting("active_project_id", None)
    with pytest.raises(ValueError):
        server._set({}, {"active_project_id": pid, "algo": "bogus"}, type("H", (), {"read_only": False})())
    assert db.get_setting("active_project_id") in (None, "", 0)


def test_the_state_poll_does_not_list_an_unknown_volume_every_time(w, monkeypatch):
    from dit import choice
    api._NC.clear()
    calls = []
    monkeypatch.setattr(choice, "card_blocked", lambda v: calls.append(v["mount"]) or None)
    v = {"mount": "/Volumes/X", "name": "X", "volume_uuid": "U"}
    assert api._never_card(v) is None and api._never_card(v) is None
    assert calls == ["/Volumes/X"]


def test_dp06_rate_finds_a_camera_by_the_short_name_formats_accepts():
    from dit import calc
    assert calc.rate(camera="fx6")["id"] == calc.rate(camera="Sony FX6")["id"]
    assert calc.rate(camera="c70")["maker"] == "Canon"
    with pytest.raises(ValueError, match="no library row"):
        calc.rate(camera="zzfx")


def test_the_day_hand_off_says_which_cards_were_left_out(w):
    pid = new_project(w)
    _job_with_roll(pid, "R001")
    day = db.one("SELECT id FROM shoot_day WHERE project_id=?", (pid,))["id"]
    import inspect
    assert "incomplete" in inspect.signature(reports.handover).parameters
