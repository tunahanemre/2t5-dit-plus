""" a drive never seen on this Mac asks before anything is done to it (dit/choice.py, docs/DRIVE-ASK-ONCE.md).

These tests attach NO disk image: the volumes are plain directories under the test root, `volumes.probe` is replaced by a table of facts and
`volumes.remount_readonly` by a recorder, so a test can prove 'not touched' by counting calls and comparing directory listings."""
import os, time, threading
import pytest
from conftest import new_project
from helpers import wait_for
from dit import audit, chain, choice, config, db, guard, notify, projects, volumes

FACTS = {}          # mount -> facts dict (what diskutil would say)
REMOUNTS = []


@pytest.fixture
def ask(w, monkeypatch):
    db.set_setting("drive_ask", True)
    db.set_setting("card_start", "ask")
    db.run("DELETE FROM drive_choice WHERE source='default'")               # these tests start from an EMPTY table of answers; the seeded default roles (STUDIO-SYS-01 / STUDIO-SYS-02 / A001) have their own tests (tests/test_drive_roles.py)
    choice.refresh_registry()
    FACTS.clear(); REMOUNTS.clear()
    w.pop = []
    w.notes = []
    monkeypatch.setattr(choice, "NOTIFIER", lambda title, text: w.notes.append((title, text)))

    def probe(mount):
        f = FACTS.get(mount)
        return dict(f) if f else None

    def remount(v):
        REMOUNTS.append(v["mount"])
        FACTS[v["mount"]]["readonly_mount"] = True
        return True, "remounted read-only"
    monkeypatch.setattr(volumes, "probe", probe)
    monkeypatch.setattr(w.hub, "volumes_dir", w.root)                       # the fake volumes are plain directories directly under the test root: that is this hub's scan root
    monkeypatch.setattr(guard, "ismount", lambda p: os.path.realpath(p) in {os.path.realpath(x) for x in FACTS})      # ... and a fake volume counts as a mounted root
    monkeypatch.setattr(volumes, "remount_readonly", remount)
    monkeypatch.setattr(w.hub, "schedule", lambda jid: w.pop.append(jid))
    monkeypatch.setattr(w.hub, "backup_ready", lambda pid: (["A"], {}))      # these tests fake the drives: a backup drive is "chosen and connected" unless a test says otherwise (tests/test_no_target.py covers the real check)
    new_project(w)
    return w


def _vol(w, name, dirs=(), files=(), markers=(), uuid=None, serial=None, cap=64 * 10**9):
    m = os.path.join(w.root, name)
    os.makedirs(m, exist_ok=True)
    for d in dirs:
        os.makedirs(os.path.join(m, d), exist_ok=True)
    for mk in markers:
        open(os.path.join(m, mk), "w").write("x")
    for f in files:
        open(os.path.join(m, f), "w").write("x")
    FACTS[m] = {"name": name, "volume_name": name, "mount": m, "device": "disk99s1", "whole_disk": "disk99", "volume_uuid": uuid, "hw_serial": serial, "serial_alt": None,
                "model": "TEST", "fs": "ExFAT", "capacity": cap, "free": cap // 2, "internal": False, "removable": True, "ejectable": True, "bus": "USB", "writable": True,
                "readonly_mount": False, "disk_image": True}
    return m


def _listing(m):
    return sorted(os.listdir(m))


def _plug(w, m):
    w.hub.ignore.pop(m, None)                      # the 4 s swallow after our own remount churn is real-time behaviour; the test plugs 'later'
    w.hub._attach(m)
    return w.hub.vols.get(m)


def _unplug(w, m):
    w.hub.ignore.pop(m, None)
    w.hub._detach(m)


def _jobs():
    return db.q("SELECT id FROM job")


def test_first_sight_of_a_card_asks_and_touches_nothing(ask):
    w = ask
    m = _vol(w, "CARD_A", dirs=["PRIVATE/M4ROOT/CLIP"], uuid="U-1", serial="S1")
    before = _listing(m)
    v = _plug(w, m)
    assert v["kind"] == "needs_choice" and v["suggestion"] == "card" and "camera card layout" in v["sug_why"]
    assert not REMOUNTS and not _jobs() and not w.pop and _listing(m) == before          # no remount, no job, no writes
    p = w.hub.pending_drives()
    assert len(p) == 1
    it = p[0]
    assert set(it) >= {"drive_key", "name", "mount", "size", "fs", "suggestion", "why", "card_family", "seen_at"}
    assert it["name"] == "CARD_A" and it["mount"] == m and it["size"] == 64 * 10**9 and it["fs"] == "ExFAT" and it["card_family"] and it["card_allowed"] is True
    assert w.notes == [("New drive: choose what it is", "CARD_A")]
    w.hub._attach(m)                                                                         # the same volume again (a wake / a second event): no second notification
    assert len(w.notes) == 1 and len(w.hub.pending_drives()) == 1 and not REMOUNTS
    assert any(e.get("a") == "drive_needs_choice" for e in audit.tail(50))
    assert db.q("SELECT * FROM drive_choice") == []                                          # asking remembers nothing yet


def test_state_lists_pending_and_hides_it_from_cards(ask):
    w = ask
    m = _vol(w, "CARD_B", dirs=["DCIM/100GOPRO"], uuid="U-2")
    _plug(w, m)
    from dit import api
    st = api.state(w.hub)
    assert [p["name"] for p in st["pending_drives"]] == ["CARD_B"] and not [c for c in st["cards"] if c.get("name") == "CARD_B"]
    assert st["settings"]["card_start"] == "ask"


def test_choose_card_protects_and_waits_for_the_explicit_start(ask):
    w = ask
    m = _vol(w, "CARD_C", dirs=["DCIM/100GOPRO"], uuid="U-3", serial="S3")
    key = _plug(w, m)["drive_key"]
    r = w.hub.choose_drive(key, "card")
    assert r["ok"] and r["copying"] is False and r["next"] == "offload"                      # fix/newdrive-copy-flow: the choice no longer starts the copy by itself
    wait_for(lambda: w.hub.vols[m].get("awaiting_copy"), 20, what="card waits")
    assert REMOUNTS == [m] and not _jobs() and not w.pop                                      # read-only remount (protection), no job
    assert w.hub.copy_card(key)["ok"]                                                          # the Start on the Offload page
    wait_for(lambda: _jobs() and w.pop, 20, what="job created")
    assert db.one("SELECT role FROM drive_choice WHERE drive_key=?", (key,))["role"] == "card"
    assert w.hub.pending_drives() == []
    assert any(e.get("a") == "drive_chosen" and e.get("role") == "card" for e in audit.tail(50))


def test_choose_ignore_is_never_touched_again(ask):
    w = ask
    m = _vol(w, "SOMETHING", dirs=["Stuff"], uuid="U-4")
    key = _plug(w, m)["drive_key"]
    assert w.hub.choose_drive(key, "ignore")["role"] == "ignore"
    assert w.hub.vols[m]["kind"] == "ignored" and not REMOUNTS and not _jobs()
    _unplug(w, m)
    v = _plug(w, m)                                                                          # plugged in again: no question, no remount, no job
    assert v["kind"] == "ignored" and w.hub.pending_drives() == [] and not REMOUNTS and not _jobs() and len(w.notes) == 0
    assert [c for c in __import__("dit.api", fromlist=["x"]).state(w.hub)["cards"] if c.get("name") == "SOMETHING"] == []


def test_choose_target_prepares_and_assigns(ask):
    w = ask
    m = _vol(w, "BACKUP_1", dirs=["Old"], uuid="U-5", serial="S5", cap=2 * 10**12)
    v = _plug(w, m)
    assert v["suggestion"] is None      # 2026-11-10: only camera media is ever suggested
    key = v["drive_key"]
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))                       # nothing written before the click
    with pytest.raises(ValueError):
        w.hub.choose_drive(key, "target", project_id=w.pid)                                  # which copy?
    r = w.hub.choose_drive(key, "target", project_id=w.pid, copy="A")
    assert r["role"] == "target" and r["assigned"] == "A" and r["drive_id"]
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL)) and w.hub.vols[m]["kind"] == "drive" and not REMOUNTS
    assert db.one("SELECT drive_id FROM drive_assign WHERE project_id=? AND role='A'", (w.pid,))["drive_id"] == r["drive_id"]
    assert db.one("SELECT role FROM drive_choice WHERE drive_key=?", (key,))["role"] == "target"
    # without a project the answer still works: the page then uses POST /api/drive/assign
    m2 = _vol(w, "BACKUP_2", uuid="U-6", cap=2 * 10**12)
    r2 = w.hub.choose_drive(_plug(w, m2)["drive_key"], "target")
    assert r2["next"] == "assign" and r2["drive_id"]


def test_a_refused_target_leaves_no_trace(ask):
    w = ask
    m = _vol(w, config.DRIVE_COPY_VOLUME, uuid="U-7")
    v = _plug(w, m)
    assert v["kind"] == "system" and w.hub.pending_drives() == []                            # post-deploy 2026-11-09: the Drive-copy volume is never asked about while it is locked
    with pytest.raises(ValueError, match="is off"):
        w.hub.prepare_drive(m)                                                               # ... and the lock still refuses Prepare
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL)) and db.q("SELECT * FROM drive_choice") == []
    assert choice.target_blocked({**v, "mount": m}) is not None                              # target_allowed is False BEFORE the click, with a reason


def test_remembered_card_waits_when_card_start_is_ask(ask):
    w = ask
    m = _vol(w, "CARD_D", dirs=["DCIM/100GOPRO"], uuid="U-8", serial="S8")
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "card"); wait_for(lambda: w.hub.vols[m].get("awaiting_copy"), 20); w.hub.copy_card(key); wait_for(lambda: _jobs(), 20)   # Copy this card = remember + protect; the Start is its own click
    n_jobs = len(_jobs()); REMOUNTS.clear()
    _unplug(w, m); FACTS[m]["readonly_mount"] = False
    v = _plug(w, m)                                                                          # second insert, card_start = ask
    wait_for(lambda: w.hub.vols[m].get("awaiting_copy"), 20, what="waiting")
    p = w.hub.pending_drives()                                                               # a waiting card is a pending item of kind "start"
    assert len(p) == 1 and p[0]["kind"] == "start" and p[0]["drive_key"] == key and REMOUNTS == [m]       # protected at insert (read-only)...
    from dit import api as _api
    assert _api.state(w.hub)["drives_pending"] == 1
    assert len(_jobs()) == n_jobs                                                            # ...but nothing copied
    from dit import api
    c = [c for c in api.state(w.hub)["cards"] if c.get("name") == "CARD_D"][0]
    assert c["awaiting_copy"] is True and c["state"] == "waiting_copy" and c["drive_key"] == key
    n_sched = len(w.pop)
    w.hub.copy_card(key)
    wait_for(lambda: len(w.pop) > n_sched, 20, what="copy after the click")           # the same card returns: its open job resumes (no second job)
    assert not w.hub.vols[m].get("awaiting_copy")


def test_remembered_card_starts_by_itself_when_card_start_is_auto(ask):
    w = ask
    m = _vol(w, "CARD_E", dirs=["DCIM/100GOPRO"], uuid="U-9")
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "card"); wait_for(lambda: w.hub.vols[m].get("awaiting_copy"), 20); w.hub.copy_card(key); wait_for(lambda: _jobs(), 20)   # Copy this card = remember + protect; the Start is its own click
    n = len(_jobs())
    db.set_setting("card_start", "auto")
    _unplug(w, m); FACTS[m]["readonly_mount"] = False
    _plug(w, m)
    wait_for(lambda: len(_jobs()) > n or len(w.pop) > 1, 20, what="auto start")
    assert not w.hub.vols[m].get("awaiting_copy") and w.hub.pending_drives() == []


def test_a_card_reformatted_in_camera_is_still_remembered_by_serial_and_label(ask):
    w = ask
    m = _vol(w, "NO NAME", dirs=["Docs"], uuid="U-10", serial="READER-9")                    # no card layout: an Ignore answer follows the same reader and label
    w.hub.choose_drive(_plug(w, m)["drive_key"], "ignore")                                   # any role proves the match
    _unplug(w, m)
    FACTS[m]["volume_uuid"] = "U-10-NEW"                                                     # reformatted: new UUID, same reader, same label
    assert _plug(w, m)["kind"] == "ignored" and w.hub.pending_drives() == []
    assert db.one("SELECT volume_uuid FROM drive_choice")["volume_uuid"] == "U-10-NEW"       # the identity follows the volume
    _unplug(w, m)
    FACTS[m].update(name="OTHER", volume_name="OTHER", volume_uuid="U-10-NEWER")             # same reader, a different label and UUID: asks again
    assert _plug(w, m)["kind"] == "needs_choice"
    _unplug(w, m)
    FACTS[m].update(name="NO NAME", volume_name="NO NAME", volume_uuid="U-10-NEW", hw_serial=None)   # no serial exposed: the UUID alone still matches
    assert _plug(w, m)["kind"] == "ignored"


def test_forget_asks_again_next_time(ask):
    w = ask
    m = _vol(w, "CARD_F", dirs=["DCIM"], uuid="U-11")
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "ignore")
    rows = choice.remembered(w.hub)
    assert [(r["name"], r["role"], r["attached"]) for r in rows] == [("CARD_F", "ignore", True)]
    out = w.hub.forget_drive(key)
    assert out["ok"] and db.q("SELECT * FROM drive_choice") == []
    _unplug(w, m)
    assert _plug(w, m)["kind"] == "needs_choice" and len(w.notes) == 2
    with pytest.raises(KeyError):
        w.hub.forget_drive(key)


def test_change_a_remembered_role(ask):
    w = ask
    m = _vol(w, "CARD_G", dirs=["DCIM"], uuid="U-12")
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "ignore")
    r = w.hub.choose_drive(key, "card")                                                       # /choose on a remembered drive = change the role; plugged in, so it applies now
    assert r["role"] == "card" and r["was"] == "ignore" and r["applied"]
    wait_for(lambda: w.hub.vols[m].get("awaiting_copy"), 20)                                  # now a card: protected, waits for Copy (card_start ask)
    assert not _jobs()
    with pytest.raises(ValueError):
        w.hub.choose_drive(key, "frisbee")
    with pytest.raises(KeyError):
        w.hub.choose_drive("kdeadbeef", "ignore")
    # an archive drive's remembered answer can be changed to ignore/target but never to card
    a = _vol(w, "4TEX77", uuid="U-ARCH")                    # an archive-pattern name that is NOT on the system list (system-list names are never asked about, post-deploy 2026-11-09)
    ka = _plug(w, a)["drive_key"]
    w.hub.choose_drive(ka, "ignore")
    with pytest.raises(ValueError):
        w.hub.choose_drive(ka, "card")
    k = {x["drive_key"]: x for x in choice.remembered(w.hub)}
    assert k[ka]["card_allowed"] is False and k[ka]["card_blocked_why"] and k[key]["card_allowed"] is True


def test_names_that_can_never_be_cards_cannot_be_chosen_as_card(ask):
    w = ask
    for nm, kw in (("2T5-QARCHIVE", dict(markers=[".2t5-assets-drive", ".system-vault-id"])), ("4TEX12", dict(dirs=["DCIM", "PRIVATE/M4ROOT"])), ("2T5-ANY", dict(dirs=["DCIM"])),
                   ("PLAINNAME", dict(dirs=["DCIM"], markers=[".2t5-volume"]))):
        m = _vol(w, nm, uuid="U-" + nm, **kw)
        v = _plug(w, m)
        assert v["kind"] == "needs_choice" and v["suggestion"] is None, (nm, v["suggestion"])
        it = [p for p in w.hub.pending_drives() if p["name"] == nm][0]
        assert it["card_allowed"] is False and it["card_blocked_why"], nm
        with pytest.raises(ValueError):
            w.hub.choose_drive(v["drive_key"], "card")
        assert not REMOUNTS and not _jobs()
        w.hub.choose_drive(v["drive_key"], "ignore")                                          # ...but ignore is fine
        assert choice.remembered(w.hub)
    r = [r for r in choice.remembered(w.hub) if r["name"] == "4TEX12"][0]
    assert r["card_allowed"] is False


def test_a_remembered_role_card_on_a_name_that_became_never_a_card_is_not_a_card(ask):
    w = ask
    m = _vol(w, "REUSED", dirs=["DCIM"], uuid="U-13")
    key = _plug(w, m)["drive_key"]
    w.hub.choose_drive(key, "ignore"); choice.set_role(key, "card")
    _unplug(w, m)
    open(os.path.join(m, ".2t5-assets-drive"), "w").write("x")                                # now carries a 2T5 marker
    v = _plug(w, m)
    assert v["kind"] == "unclassified" and "never be a card" in v["why"] and not REMOUNTS


def test_seeding_on_upgrade_remembers_registered_targets_and_touches_nothing(ask, monkeypatch):
    w = ask
    did = db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,first_seen,last_seen) VALUES(?,?,?,?,?,?)", ("STUDIO-SYS-04", "SER-4", "UUID-4", 2 * 10**12, db.now(), db.now()))
    db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,sentinel_id,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)", ("BACKUP-X", None, "UUID-X", 10**12, "SENT-X", db.now(), db.now()))     # carries the DIT marker: really was a backup drive
    for k in ("drive_choice_seeded", "card_start"):
        db.run("DELETE FROM setting WHERE key=?", (k,))
    monkeypatch.setattr(volumes, "remount_readonly", lambda v: (_ for _ in ()).throw(AssertionError("the upgrade must not remount anything")))
    assert choice.seed_once() == 1                                                            # STUDIO-SYS-04 (a 2T5-* volume, no marker) is not seeded
    assert choice.seed_once() == 0                                                            # once only
    assert {(r["name"], r["role"], r["source"]) for r in choice.remembered()} == {("BACKUP-X", "target", "seed")}
    assert db.get_setting("card_start") == "ask"                                              # 2026-11-11: history no longer seeds 'auto': the copy starts on the person's Start press
    # a seeded drive follows its answer on the next attach (sentinel present -> an ordinary backup drive)
    m = _vol(w, "BACKUP-X", uuid="UUID-X", markers=[config.DRIVE_SENTINEL])
    assert _plug(w, m)["kind"] == "drive" and w.hub.pending_drives() == []
    # everything else asks once (a system-list name like STUDIO-ARCHIVE-A is never asked about since 2026-11-09: tests/test_postdeploy_fixes.py)
    m2 = _vol(w, "2T5-QARCHIVE", uuid="UUID-WA", markers=[".2t5-assets-drive", ".system-vault-id"], cap=4 * 10**12)
    v2 = _plug(w, m2)
    assert v2["kind"] == "needs_choice" and not REMOUNTS
    # a fresh Mac (no history) asks before it copies
    for t in ("drive_assign", "drive_choice", "drive", "job", "project"):
        db.run("DELETE FROM %s" % t) if t != "project" else None
    db.run("DELETE FROM project")
    for k in ("drive_choice_seeded", "card_start"):
        db.run("DELETE FROM setting WHERE key=?", (k,))
    choice.seed_once()
    assert db.get_setting("card_start") == "ask"


def test_the_card_start_setting_is_validated(w):
    assert db.get_setting("card_start") in ("ask", "auto")
    assert config.DEFAULTS["card_start"] == "ask"


def test_human_only_and_the_agent_can_read_pending(ask):
    import server
    w = ask
    class H:  # a request that carries an agent token
        def __init__(self, hd): self.headers = hd; self.path = "/api/drives/kabc/choose"
    with pytest.raises(projects.Refused):
        server._human_only(H({"Authorization": "Bearer x", "X-DIT-Agent": "dit"}))
    server._human_only(H({}))                                                                  # a person at the page: fine
    from dit import door
    assert "drives_pending" in door.READ_VERBS and not [v for v in door.WRITE_VERBS if "choose" in v or "choice" in v]
    m = _vol(w, "CARD_H", dirs=["DCIM"], uuid="U-14")
    _plug(w, m)
    assert [p["name"] for p in door.read(w.hub, "drives_pending", {})["pending"]] == ["CARD_H"]


def test_unplugging_a_pending_drive_withdraws_the_question(ask):
    w = ask
    m = _vol(w, "CARD_I", dirs=["DCIM"], uuid="U-15")
    key = _plug(w, m)["drive_key"]
    assert db.one("SELECT active FROM alert WHERE dedupe=?", ("newdrive:" + key,))["active"] == 1
    _unplug(w, m)
    assert w.hub.pending_drives() == [] and db.one("SELECT active FROM alert WHERE dedupe=?", ("newdrive:" + key,))["active"] == 0
    with pytest.raises(KeyError):
        w.hub.choose_drive(key, "card")


def test_every_remembered_drive_is_listed_including_the_ones_the_old_rule_hid(ask):
    """2026-11-10: the remembered list shows a 2T5- drive and the locked Drive copy as well; each says what it can be."""
    choice.remember({"name": "STUDIO-ARCHIVE-A", "volume_uuid": "U-SYS-1", "capacity": 10 ** 12}, "ignore")
    choice.remember({"name": "STUDIO-SYS-02", "volume_uuid": "U-SYS-2", "capacity": 10 ** 12}, "ignore")
    choice.remember({"name": "BACKUP-A", "volume_uuid": "U-OK-1", "capacity": 10 ** 12}, "target")
    rows = {r["name"]: r for r in choice.remembered(ask.hub)}
    assert set(rows) == {"STUDIO-ARCHIVE-A", "STUDIO-SYS-02", "BACKUP-A"}, rows.keys()
    assert rows["STUDIO-ARCHIVE-A"]["target_allowed"] is True and rows["STUDIO-ARCHIVE-A"]["card_allowed"] is False      # a normal drive he may set to Backup; never a camera card
    assert rows["STUDIO-SYS-02"]["target_allowed"] is False                                                        # the Drive copy keeps its own lock
