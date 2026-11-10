"""Review batch F2 (offload, drives and clips screens): stale card prompt, Eject, single-Mac link bar, readable report names, node name, state ETag.
No disk image is attached: volumes are plain directories and `volumes.eject` is replaced by a recorder."""
import json, os, urllib.request, urllib.error
import pytest
from conftest import new_project
from helpers import wait_for
from dit import api, db, door, dual, node, volumes
from test_drive_ask_once import ask, _vol, _plug, _unplug, _jobs, FACTS   # fixtures and helpers of the ask-once tests
import server


def _remembered_card(w, name, uuid):
    m = _vol(w, name, dirs=["DCIM/100GOPRO"], uuid=uuid, serial="S-" + uuid)
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "card"); wait_for(lambda: w.hub.vols[m].get("awaiting_copy"), 20); w.hub.copy_card(key); wait_for(lambda: _jobs(), 20)   # Copy this card = remember + protect; the Start is its own click
    return m, key


# ---- ux-shoot-day-01: a stale 'Copy this card' prompt ----
def test_prompt_is_dropped_once_a_newer_copy_exists(ask):
    w = ask
    m, key = _remembered_card(w, "CARD_F2A", "U-F2A")
    _unplug(w, m); FACTS[m]["readonly_mount"] = False
    _plug(w, m)
    wait_for(lambda: w.hub.vols[m].get("awaiting_copy"), 20, what="held")
    assert [p["kind"] for p in w.hub.pending_drives()] == ["start"]
    w.hub.vols[m]["awaiting_after_job"] = -1                   # a copy of this card exists that is newer than the hold
    assert w.hub.pending_drives() == []
    assert not w.hub.vols[m].get("awaiting_copy")
    c = [c for c in api.state(w.hub)["cards"] if c.get("name") == "CARD_F2A"][0]
    assert c["awaiting_copy"] is False and c["state"] != "waiting_copy"


def test_a_card_mounted_before_a_restart_with_its_copy_open_is_not_held_again(ask):
    w = ask
    m, key = _remembered_card(w, "CARD_F2B", "U-F2B")
    v = w.hub.vols[m]
    w.hub.boot_mounts = set(w.hub.boot_mounts) | {m}
    n = len(_jobs())
    w.hub._on_card(v, False)                                   # what a restart does with a card that was already mounted
    assert not w.hub.vols[m].get("awaiting_copy") and w.hub.pending_drives() == []
    assert len(_jobs()) == n                                   # no second job either


# ---- ux-shoot-day-04: Eject ----
def test_eject_refuses_an_unverified_card_and_ejects_a_verified_one(ask, monkeypatch):
    w = ask
    m, key = _remembered_card(w, "CARD_F2C", "U-F2C")
    calls = []
    monkeypatch.setattr(volumes, "eject", lambda mount: (calls.append(mount), (True, "ejected"))[1])
    db.run("UPDATE job SET state='running' WHERE source_uuid='U-F2C'")
    with pytest.raises(door.Denied):
        door.eject_volume(w.hub, m)
    assert calls == []
    db.run("UPDATE job SET state='done' WHERE source_uuid='U-F2C'")
    assert door.eject_volume(w.hub, m)["ejected"] == "CARD_F2C"
    assert calls == [m]
    with pytest.raises(ValueError):
        door.eject_volume(w.hub, "/no/such/mount")


def test_eject_route_is_a_human_post(ask, monkeypatch):
    w = ask
    server.HUB = w.hub
    a = server.serve("127.0.0.1", 0, server.Handler)
    try:
        port = a.server_address[1]
        r = urllib.request.Request("http://127.0.0.1:%d/api/volume/eject" % port, method="POST", data=json.dumps({"mount": "/nope"}).encode(), headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(r, timeout=20)
        assert e.value.code == 400
    finally:
        a.shutdown()


# ---- ux-shoot-day-02: one Mac, no 'other Mac away' ----
def test_single_mac_link_is_neutral(w, monkeypatch):
    class Sync:
        peers = []
        def info(self): return {"state": "not_syncing", "reason": "the other Mac is not reachable", "peer": None}
    monkeypatch.setattr(dual, "SYNC", Sync())
    monkeypatch.setattr(dual.group, "enabled", lambda: False)
    L = dual.link_info(w.hub)
    assert L["state"] == "single" and L["tone"] == "idle" and L["text"] == "This Mac only"
    Sync.peers = ["http://other:2561"]
    assert dual.link_info(w.hub)["tone"] == "bad"              # a peer was set up and is gone: that is still a warning


# ---- sync-9: a node name a person can tell apart ----
def test_default_node_name():
    assert node.default_name("studio-mac", "Macmini9,1") == "studio-mac"
    assert node.default_name("Mac", "MacBookPro18,3") == "MacBook Pro"
    assert node.default_name("localhost", "Mac14,2") == "localhost"
    assert node.default_name("Mac", "Macmini9,1") == "Mac mini"


# ---- ux-shoot-day-09: readable report names ----
def test_report_titles(w):
    new_project(w)
    pid = w.pid
    assert api.report_title("project", "project%d" % pid).startswith("Project report, ")
    assert api.report_title("card", "job99999") == "Card report, card 99999"
    assert api.report_title("thumbs", "weird") == "Thumbnail sheet, weird"


# ---- speed-7: an unchanged state is a 304 ----
def test_state_answers_304_when_nothing_changed(w):
    server.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    try:
        url = "http://127.0.0.1:%d/api/state" % a.server_address[1]
        with urllib.request.urlopen(url, timeout=20) as r:
            tag = r.headers["ETag"]; assert r.status == 200 and tag
        with urllib.request.urlopen(url, timeout=20) as r:
            second = json.loads(r.read())
        req = urllib.request.Request(url, headers={"If-None-Match": tag})
        try:
            urllib.request.urlopen(req, timeout=20).close(); pytest.fail('expected 304')
        except urllib.error.HTTPError as e:
            assert e.code == 304
    finally:
        a.shutdown()


# ---- ux-shoot-day-12: the Resolve tile must not carry the class of the new-drive dialog (.dv draws a box) ----
def test_nle_resolve_tile_does_not_use_the_drive_dialog_class():
    src = open(os.path.join(os.path.dirname(__file__), "..", "ui", "sync.js")).read()
    assert "['resolve', 'Dv', 'dv'," not in src and "'rsv'" in src
