"""2026-11-09 pre-deploy fixes: (1) Prepare refuses a system volume, (2) one-time cleanup of backup-drive answers that old seeding invented, (4) 2.35:1 first in the player's aspect list.
No disk image: plain directories and faked probe facts (the helpers of test_drive_ask_once)."""
import os
import re
import pytest
from dit import audit, choice, config, db, guard, volumes
from test_drive_ask_once import ask, _vol, FACTS, REMOUNTS     # noqa: F401  (fixture + helpers)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYSTEM = ("STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-VAULT-A", "STUDIO-VAULT-B", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B", "ARCH05", "ARCH09")


@pytest.fixture
def sysvols(monkeypatch):
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM)


# ---- 1. Prepare refuses a system volume ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["STUDIO-ARCHIVE-A", "STUDIO-VAULT-B", "STUDIO-SYS-04", "ARCH05", "STUDIO-SYS-04 1"])
def test_prepare_refuses_a_system_volume_and_writes_nothing(ask, sysvols, name):
    w = ask
    m = _vol(w, name, uuid="U-" + name)
    before = sorted(os.listdir(m))
    with pytest.raises(ValueError) as e:
        w.hub.prepare_drive(m)
    assert "is one of your system drives: it is never a backup drive. Nothing was written to it." in str(e.value)
    assert guard.base_name(name) in str(e.value)
    assert sorted(os.listdir(m)) == before and not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    assert db.one("SELECT 1 FROM drive_choice WHERE name=?", (name,)) is None


def test_the_low_level_writer_refuses_too(ask, sysvols):
    m = _vol(ask, "STUDIO-ARCHIVE-B")
    with pytest.raises(guard.GuardError, match="system drives"):
        volumes.prepare_drive(m, "TOKEN")
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_choose_and_rechoose_routes_refuse_a_system_volume(ask, sysvols):
    w = ask
    m = _vol(w, "STUDIO-SYS-04", uuid="UUID-S4", dirs=["Projects"])
    w.hub.ignore.pop(m, None); w.hub._attach(m)
    key = w.hub.vols[m].get("drive_key")
    assert key
    with pytest.raises(ValueError, match="system drives"):
        w.hub.choose_drive(key, "target")                       # the Prepare button of the new-drive ask
    # a remembered answer changed from Setup -> Drives, plugged in or not
    choice.remember(w.hub.vols[m], "ignore", "user")
    with pytest.raises(ValueError, match="system drives"):
        w.hub._rechoose(key, "target")
    assert db.one("SELECT role FROM drive_choice WHERE drive_key=?", (key,))["role"] == "ignore"
    assert not os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


def test_an_ordinary_drive_can_still_be_prepared(ask, sysvols):
    w = ask
    m = _vol(w, "BACKUP-OK", uuid="UUID-OK")
    w.hub.prepare_drive(m)
    assert os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))


# ---- 2. one-time cleanup of wrongly seeded backup drives ----------------------------------------------------------------------------------
def _choice_row(key, name, source, role="target", uuid=None):
    db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           (key, role, name, None, uuid or key, 10**12, None, None, source, db.now(), db.now()))


def test_cleanup_removes_only_seeded_blocked_rows_logs_them_and_runs_once(w, monkeypatch):
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", SYSTEM)
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ("EXCL-1",))
    for t in ("drive_choice",):
        db.run("DELETE FROM %s" % t)
    db.run("DELETE FROM setting WHERE key='drive_choice_cleanup_1'")
    _choice_row("k-wa", "STUDIO-ARCHIVE-A", "seed")
    _choice_row("k-bb", "STUDIO-VAULT-B", "seed")
    _choice_row("k-s4", "STUDIO-SYS-04 1", "seed")                    # macOS suffix: still STUDIO-SYS-04
    _choice_row("k-ex", "EXCL-1", "seed")
    _choice_row("k-4t", "ARCH07", "seed")                          # 4TE## name pattern, not in the configured list: still blocked
    _choice_row("k-ok", "BACKUP-X", "seed")                       # a real old backup drive: stays
    _choice_row("k-me", "STUDIO-ARCHIVE-A", "user")                    # HE chose this one himself with the same name: stays
    _choice_row("k-pr", "STUDIO-SYS-04", "prepared")                  # his own Prepare click: stays
    before_rows = {r["drive_key"]: dict(r) for r in db.q("SELECT * FROM drive_choice")}
    n = choice.cleanup_seeded_once()
    assert n == 5
    left = {r["drive_key"] for r in db.q("SELECT drive_key FROM drive_choice")}
    assert left == {"k-ok", "k-me", "k-pr"}
    assert {r["drive_key"]: dict(r) for r in db.q("SELECT * FROM drive_choice")} == {k: before_rows[k] for k in left}      # the survivors are untouched, field by field
    logged = {a["key"]: a for a in audit.tail(200) if a.get("a") == "drive_choice_cleanup"}
    assert set(logged) == {"k-wa", "k-bb", "k-s4", "k-ex", "k-4t"}
    for k, a in logged.items():
        assert a["row"] == before_rows[k]                         # the whole row, so it can be restored
    # once per Mac: a row that appears later (or is seeded again) is not touched by a second run
    _choice_row("k-late", "STUDIO-VAULT-A", "seed")
    assert choice.cleanup_seeded_once() == 0
    assert db.one("SELECT 1 FROM drive_choice WHERE drive_key='k-late'")
    assert db.get_setting("drive_choice_cleanup_1")


def test_cleanup_touches_no_volume_and_start_runs_it(ask, sysvols, monkeypatch):
    w = ask
    m = _vol(w, "STUDIO-ARCHIVE-A", uuid="U-WA", markers=[".system-vault-id"])
    before = sorted(os.listdir(m))
    db.run("DELETE FROM drive_choice"); db.run("DELETE FROM setting WHERE key='drive_choice_cleanup_1'")
    _choice_row("k-wa", "STUDIO-ARCHIVE-A", "seed", uuid="U-WA")
    monkeypatch.setattr(volumes, "remount_readonly", lambda v: (_ for _ in ()).throw(AssertionError("the cleanup must not touch a volume")))
    assert choice.cleanup_seeded_once() == 1
    assert sorted(os.listdir(m)) == before and not REMOUNTS
    import inspect
    from dit import chain
    assert "choice.cleanup_seeded_once()" in inspect.getsource(chain.Hub.start)       # runs at every start, a no-op after the first


def test_drive_choice_is_local_to_each_mac():
    """dual/repl do not replicate drive_choice, so each Mac cleans its own rows and nothing travels (checked in the source, not assumed)."""
    for fn in ("repl.py", "dual.py"):
        assert "drive_choice" not in open(os.path.join(ROOT, "dit", fn)).read(), fn


# ---- 4. 2.35:1 first ------------------------------------------------------------------------------------------------------------------------
def test_player_aspect_list_starts_with_2_35_and_keeps_2_39():
    src = open(os.path.join(ROOT, "ui", "player.js")).read()
    m = re.search(r"const RATIOS = \[(.*?)\];", src)
    labels = re.findall(r"\['([^']+)',", m.group(1))
    assert labels[0] == "2.35:1"
    assert "2.39:1" in labels and labels.count("2.35:1") == 1
    assert labels == ["2.35:1", "16:9", "9:16", "4:3", "1:1", "4:5", "2.39:1", "1.85:1", "2:1"]
    assert "['2.35:1', 2.35," in m.group(1)


def test_no_other_shipped_file_lists_aspect_presets():
    """Where else could a frame-line / mask / crop preset list live? Only the player has one; a second list would have to start with 2.35:1 as well."""
    for top in ("ui", "dit", "app"):
        for dp, dns, fns in os.walk(os.path.join(ROOT, top)):
            dns[:] = [d for d in dns if d not in ("vendor", "node_modules", "wailsjs", "dist")]
            for fn in fns:
                if fn.endswith((".js", ".py", ".go", ".html")) and fn != "player.js":
                    t = open(os.path.join(dp, fn), errors="replace").read()
                    assert not re.search(r"['\"]2\.39:1['\"]|['\"]1\.85:1['\"]", t), "%s lists aspect presets: put 2.35:1 first there too" % os.path.join(dp, fn)
