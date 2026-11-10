"""Post-deploy review fixes, group G (guards) and the US-spelling additions: the STUDIO-SYS-02 lock at every writer, classify order, re-attach on the lock switch, the macOS suffix rule.
Plain directories and faked probe facts (the helpers of test_drive_ask_once)."""
import os
import pytest
from dit import api, audit, chain, choice, config, dailies, db, door, export, guard, proxy, volumes
from test_drive_ask_once import ask, _vol, FACTS, REMOUNTS     # noqa: F401  (fixture + helpers)

LOCKED_NAMES = ("STUDIO-SYS-02", "studio-sys-02", "STUDIO-SYS-02 1 2", "STUDIO-SYS-02 1", "ＳＴＵＤＩＯ-STUDIO-SYS-02")


# ---- 1. every writer asks guard.is_drive_copy (lower case, macOS suffixes, full-width forms) ------------------------------------------------
@pytest.mark.parametrize("name", LOCKED_NAMES)
def test_export_refuses_the_locked_drive_copy_volume_by_any_spelling(w, monkeypatch, name):
    top = os.path.join(w.root, name); os.makedirs(top)
    monkeypatch.setattr(config, "VOLUMES", w.root)
    db.set_setting("drive_copy_enabled", False)
    why = export.folder_ok(top)
    assert why == guard.PROTECTED_DRIVE_TEXT, (name, why)


@pytest.mark.parametrize("name", LOCKED_NAMES)
def test_dailies_destination_refuses_the_drive_copy_volume_by_any_spelling(w, monkeypatch, name):
    root = os.path.join(w.root, name); os.makedirs(root)
    monkeypatch.setattr(guard, "_mounted", lambda r: None)
    assert dailies._dest_guard(root) == guard.PROTECTED_DRIVE_TEXT, name


@pytest.mark.parametrize("name", LOCKED_NAMES)
def test_proxy_prove_refuses_the_drive_copy_volume_by_any_spelling(w, monkeypatch, name):
    root = os.path.join(w.root, name); os.makedirs(root)
    monkeypatch.setattr(guard, "prove", lambda r, uuid_check=True: None)
    assert proxy._prove(root) == guard.PROTECTED_DRIVE_TEXT, name


def test_the_three_sites_no_longer_compare_names_by_hand():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for fn in ("export.py", "dailies.py", "proxy.py"):
        src = open(os.path.join(root, "dit", fn)).read()
        assert "== config.DRIVE_COPY_VOLUME" not in src, fn


# ---- 4. the suffix rule ---------------------------------------------------------------------------------------------------------------------
def test_only_macos_duplicate_suffixes_are_stripped_when_comparing(monkeypatch):
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "STUDIO-SYS-02")
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", ("STUDIO-SYS-04", "CAM"))
    assert guard.is_drive_copy("STUDIO-SYS-02 1 2") and guard.is_drive_copy("studio-sys-02 12") and guard.is_drive_copy("STUDIO-SYS-02")
    assert not guard.is_drive_copy("STUDIO-SYS-02 2024") and not guard.is_drive_copy("STUDIO-SYS-02 100") and not guard.is_drive_copy("STUDIO-SYS-02 0")
    assert guard.system_volume_name("STUDIO-SYS-04 7") and guard.system_volume_name("STUDIO-SYS-04 1 2")
    assert not guard.system_volume_name("CAM 2024")
    assert guard.base_name("CAM 2024") == "CAM"                      # the display form is untouched (it still strips any ' N')


# ---- 2. classify decides the lock BEFORE looking at the volume --------------------------------------------------------------------------------
def test_a_locked_drive_copy_volume_with_a_sentinel_is_system_and_gets_no_drive_row(ask, monkeypatch):
    w = ask
    db.set_setting("drive_copy_enabled", False)
    m = _vol(w, "STUDIO-SYS-02", uuid="U-STUDIO_SYS_02", markers=[config.DRIVE_SENTINEL])
    stats = []
    real = guard.sentinel_of
    monkeypatch.setattr(guard, "sentinel_of", lambda r: stats.append(r) or real(r))
    w.hub.ignore.pop(m, None); w.hub._attach(m)
    assert w.hub.vols[m]["kind"] == "system" and db.q("SELECT * FROM drive") == [] and w.hub.pending_drives() == []
    assert stats == []                                               # no sentinel stat on the locked Drive mirror
    assert not [c for c in api.state(w.hub)["cards"] if c["type"] == "drive"]


# ---- 3. the lock switch re-attaches a plugged STUDIO-SYS-02, both directions ------------------------------------------------------------------------
def test_unlock_makes_a_plugged_drive_copy_volume_reachable_and_lock_closes_it_again(ask):
    w = ask
    db.set_setting("drive_copy_enabled", False)
    m = _vol(w, "STUDIO-SYS-02", uuid="U-STUDIO_SYS_02")
    w.hub.ignore.pop(m, None); w.hub._attach(m)
    assert w.hub.vols[m]["kind"] == "system"
    out, _undo = door._do(w.hub, "drive_copy.unlock", {}, "test")
    assert db.get_setting("drive_copy_enabled") is True
    assert w.hub.vols[m]["kind"] == "unclassified"                   # Prepare / role D reachable without a re-plug
    assert choice.target_blocked({**w.hub.vols[m], "mount": m}) is None
    w.hub.prepare_drive(m)
    assert w.hub.vols[m]["kind"] == "drive" and os.path.exists(os.path.join(m, config.DRIVE_SENTINEL))
    probes = []
    real = volumes.probe
    volumes.probe = lambda mm: probes.append(mm) or real(mm)
    try:
        door._do(w.hub, "drive_copy.lock", {}, "test")
    finally:
        volumes.probe = real
    assert db.get_setting("drive_copy_enabled") is False
    assert w.hub.vols[m]["kind"] == "system" and probes == []        # closed in memory only: no re-probe, nothing read from the volume
    assert choice.target_blocked({**w.hub.vols[m], "mount": m}) is not None
    assert w.hub.pending_drives() == []


# ---- spelling additions ------------------------------------------------------------------------------------------------------------------------
def test_us_spelling_in_the_remaining_display_strings():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = lambda f: open(os.path.join(root, "dit", f)).read()
    assert 'why="canceled by you"' in src("chain.py") and "cancelled by you" not in src("chain.py")
    assert "initializes accordingly" in src("cameras.py") and "initialises" not in src("cameras.py")
    assert "Canceled (nothing was copied)" in src("api.py") and "Cancelled (nothing was copied)" not in src("api.py")
    assert "the neighboring clips" in src("slateai.py")
    assert "'cancelled'" in src("chain.py")                                       # the stored state value is NOT renamed


def test_the_locked_text_is_the_agreed_sentence():
    assert guard.DRIVE_COPY_LOCKED_TEXT % "STUDIO-SYS-02" == "Drive copy (STUDIO-SYS-02) is off, so this is not a backup drive."


def test_system_ignored_labels_the_drive_copy_volume(ask):
    w = ask
    m1 = _vol(w, "STUDIO-SYS-02", uuid="U-A"); m2 = _vol(w, "STUDIO-SYS-04", uuid="U-B"); m3 = _vol(w, "STUDIO-SYS-03", uuid="U-C")
    for m in (m1, m2, m3):
        w.hub.ignore.pop(m, None); w.hub._attach(m)
    assert w.hub.system_ignored() == ["Drive copy (off)"]          # 2026-11-10: STUDIO-SYS-03 / STUDIO-SYS-04 are ordinary drives the popup asks about; only the locked Drive copy (and the boot disk) is still silent
