"""Telegram tiers.
Telegram gets completions and big fails only; everything else stays in the alert bell. Setting telegram_mode: "important" (default) / "everything".
Pins the tier of every kind the app raises (read with ast, no app needed), the setting, and what notify.alert() queues."""
import pytest
from flush_harness import patch_guard, fresh_db
from dit import config, db, notify
from test_alert_severity import server_levels

COMPLETIONS = {"safe", "day_summary", "card_formatted", "report_built"}
FAILS = {"card_halted", "blocked", "mhl_failed", "source_mismatch", "done_job_incomplete", "one_copy", "drive_missing", "card_removed", "internal_full", "server_down", "sync_broken"}
FAILS_IF_BAD = {"copy_error", "verification_failed"}
# the owner's list of things that must NOT reach Telegram: no project, card waiting, new drive, ro_failed, info and warn chatter
BELL_ONLY = {"no_project", "card_waiting", "card_waiting_drive", "new_drive", "unclassified", "ro_failed", "settings_check", "decode_warn", "meta_failed", "report_failed",
             "gaps_open", "door", "disk_nearly_full", "internal_low", "not_primary", "no_drive", "excluded_plugged", "drive_other_project", "folder_suffix",
             "verify_method_changed", "roll_clash", "unresolved_identity", "camera_mismatch", "drive_formatted", "clearance_withdrawn", "gaps_at_close",
             "tree_invalid", "tree_failed", "tree_role_failed", "move_failed", "decode_failed", "role_choice", "clearance_invalid",
             "sync_drift", "sync_sound_card", "sync_tc_jam"}


def test_tiers_of_named_kinds():
    for k in COMPLETIONS:
        assert notify.tg_tier(k, "ok") == "completion", k
        assert notify.tg_tier(k, "warn") == "completion", k           # "Safe to eject" with an identity note is still a completion
    for k in FAILS:
        assert notify.tg_tier(k, "bad") == "fail" and notify.tg_tier(k, "warn") == "fail", k
    for k in FAILS_IF_BAD:
        assert notify.tg_tier(k, "bad") == "fail", k
        assert notify.tg_tier(k, "warn") == "bell", k                   # a soft Drive-copy (role D) failure stays in the bell
    for k in BELL_ONLY:
        for lv in ("info", "ok", "warn", "bad"):
            assert notify.tg_tier(k, lv) == "bell", (k, lv)


def test_default_mode_sends_only_completions_and_fails():
    assert config.DEFAULTS["telegram_mode"] == "important"
    assert notify.wants_telegram("safe", "ok", "important") and notify.wants_telegram("copy_error", "bad", "important")
    assert not notify.wants_telegram("new_drive", "info", "important") and not notify.wants_telegram("no_project", "warn", None)


def test_everything_mode_sends_every_allowed_alert():
    assert notify.wants_telegram("new_drive", "info", "everything") and notify.wants_telegram("card_waiting", "warn", "everything")
    assert notify.MODES == ("important", "everything")


def test_every_raised_kind_has_a_deliberate_tier():
    """A new alert kind must be placed on purpose: either in a Telegram tier or in BELL_ONLY above. Failing here means: decide which, then add it."""
    raised = set(server_levels())
    known = COMPLETIONS | FAILS | FAILS_IF_BAD | BELL_ONLY
    # kinds raised only from repl.py's string building are not visible to ast: server_down / sync_broken are pinned in FAILS above
    unknown = sorted(raised - known)
    assert not unknown, "alert kinds with no decided Telegram tier: %s" % unknown


def test_every_telegram_kind_is_really_raised_somewhere():
    raised = set(server_levels()) | {"server_down", "sync_broken"}      # the sync watch picks server_down / sync_broken with a conditional expression
    for k in COMPLETIONS | FAILS | FAILS_IF_BAD:
        assert k in raised, "%s is in a Telegram tier but nothing raises it" % k


@pytest.fixture
def env(tmp_path, monkeypatch):
    patch_guard(monkeypatch)
    fresh_db(str(tmp_path))
    monkeypatch.setattr(notify, "creds", lambda: ("T", "C"))             # a Telegram bot is set up
    return tmp_path


def state(aid): return db.one("SELECT tg_state FROM alert WHERE id=?", (aid,))["tg_state"]


def test_alert_queues_by_tier_in_default_mode(env):
    assert state(notify.alert("safe", "Safe to eject", level="ok")) == "pending"
    assert state(notify.alert("copy_error", "Copy error", level="bad")) == "pending"
    assert state(notify.alert("no_project", "no project", level="warn")) == "off"
    assert state(notify.alert("new_drive", "new card", level="info")) == "off"
    assert state(notify.alert("ro_failed", "ro", level="info")) == "off"
    assert state(notify.alert("copy_error", "role D soft failure", level="warn", dedupe="d1")) == "off"
    assert state(notify.alert("decode_warn", "x", level="info", telegram=False)) == "off"


def test_alert_queues_everything_in_everything_mode(env):
    db.set_setting("telegram_mode", "everything")
    assert state(notify.alert("new_drive", "new card", level="info")) == "pending"
    assert state(notify.alert("no_project", "no project", level="warn")) == "pending"
    assert state(notify.alert("decode_warn", "x", level="info", telegram=False)) == "off"      # a caller's own telegram=False still wins


def test_without_a_bot_the_mac_notification_path_is_unchanged(tmp_path, monkeypatch):
    patch_guard(monkeypatch)
    fresh_db(str(tmp_path))
    monkeypatch.setattr(notify, "creds", lambda: (None, None))
    assert state(notify.alert("new_drive", "new card", level="info")) == "pending"             # Notification Center fallback keeps its behaviour


def test_sync_broken_needs_over_30_minutes_then_resolves(env):
    from dit import repl
    r = object.__new__(repl.Replicator)
    r.st = {"state": "offline", "detail": "no answer"}
    n = lambda: db.one("SELECT COUNT(*) n FROM alert WHERE dedupe='syncbroken' AND active=1")["n"]
    r._broken_watch(now=1000.0)
    r._broken_watch(now=1000.0 + 29 * 60)
    assert n() == 0                                              # a short hiccup is silent
    r._broken_watch(now=1000.0 + 31 * 60)
    assert n() == 1
    a = db.one("SELECT kind, level, tg_state FROM alert WHERE dedupe='syncbroken'")
    assert (a["kind"], a["level"], a["tg_state"]) == ("server_down", "bad", "pending")
    r._broken_watch(now=1000.0 + 60 * 60)
    assert db.one("SELECT COUNT(*) n FROM alert WHERE dedupe='syncbroken'")["n"] == 1      # once, not every tick
    r.st = {"state": "up_to_date"}
    r._broken_watch(now=1000.0 + 61 * 60)
    assert n() == 0
    r.st = {"state": "reseed", "detail": "different lineage"}
    r._broken_watch(now=5000.0)
    r._broken_watch(now=5000.0 + 31 * 60)
    assert db.one("SELECT kind FROM alert WHERE dedupe='syncbroken' AND active=1")["kind"] == "sync_broken"


def test_status_reports_the_mode(env):
    assert notify.status()["mode"] == "important"
    db.set_setting("telegram_mode", "everything")
    assert notify.status()["mode"] == "everything"
