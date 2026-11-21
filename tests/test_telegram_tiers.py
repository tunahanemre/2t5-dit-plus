"""Telegram tiers.
Telegram gets completions and big fails only; everything else stays in the alert bell. Setting telegram_mode: "important" (default) / "everything".
Pins the tier of every kind the app raises (read with ast, no app needed), the setting, and what notify.alert() queues."""
import pytest
from flush_harness import patch_guard, fresh_db
from dit import config, db, notify
from test_alert_severity import server_levels

COMPLETIONS = {"safe"}
FAILS = {"card_halted", "blocked", "mhl_failed", "source_mismatch", "done_job_incomplete", "card_removed"}
FAILS_IF_BAD = {"copy_error", "verification_failed"}
# 2026-11-11 (after ⚠️ messages for a missing drive, "one copy only" and an identity note):
# the owner's list of things that must NOT reach Telegram: drive not connected, one copy only, identity, copying anyway, clearance, no project, card waiting, new drive, info and warn chatter
BELL_ONLY = {"one_copy", "drive_missing", "internal_full", "server_down", "sync_broken", "day_summary", "card_formatted", "report_built", "locate",
             "no_project", "card_waiting", "card_waiting_drive", "new_drive", "unclassified", "ro_failed", "settings_check", "decode_warn", "meta_failed", "report_failed",
             "gaps_open", "door", "disk_nearly_full", "internal_low", "not_primary", "no_drive", "excluded_plugged", "drive_other_project", "folder_suffix",
             "verify_method_changed", "roll_clash", "unresolved_identity", "camera_mismatch", "drive_formatted", "clearance_withdrawn", "gaps_at_close",
             "tree_invalid", "tree_failed", "tree_role_failed", "move_failed", "decode_failed", "role_choice", "clearance_invalid",
             "sync_drift", "sync_sound_card", "sync_tc_jam",
             "already_copied", "update_available"}        # 2026-11-21: both are information for the bell (a card that was already copied; a newer version exists), never a Telegram line (Telegram = milestones, completions, big fails)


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
    # kinds raised only from repl.py's string building are not visible to ast: server_down / sync_broken are pinned in BELL_ONLY above
    unknown = sorted(raised - known)
    assert not unknown, "alert kinds with no decided Telegram tier: %s" % unknown


def test_every_telegram_kind_is_really_raised_somewhere():
    raised = set(server_levels())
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
    assert (a["kind"], a["level"], a["tg_state"]) == ("server_down", "bad", "off")           # in the bell, not on Telegram (2026-11-11)
    r._broken_watch(now=1000.0 + 60 * 60)
    assert db.one("SELECT COUNT(*) n FROM alert WHERE dedupe='syncbroken'")["n"] == 1      # once, not every tick
    r.st = {"state": "up_to_date"}
    r._broken_watch(now=1000.0 + 61 * 60)
    assert n() == 0
    r.st = {"state": "reseed", "detail": "different lineage"}
    r._broken_watch(now=5000.0)
    r._broken_watch(now=5000.0 + 31 * 60)
    assert db.one("SELECT kind FROM alert WHERE dedupe='syncbroken' AND active=1")["kind"] == "sync_broken"


def sent_texts(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "_post", lambda t, c, text: out.append(text) or True)       # the sender is mocked: no test ever sends a real Telegram message
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)
    return out


def mk_job(jid, uuid="F1860868", files=23, nbytes=10152326798, pid=1):
    db.run("INSERT OR IGNORE INTO project(id,name,created) VALUES(1,'TEST-PROJECT','2026-11-11')")
    db.run("INSERT INTO job(id,project_id,day_id,state,created,algo,source_uuid,total_files,total_bytes) VALUES(?,?,1,'done','2026-11-11','xxh64',?,?,?)", (jid, pid, uuid, files, nbytes))


SAFE = "Safe to eject: 2 verified copies, 23 files, 10.2 GB."


def test_wording_of_the_completion(env, monkeypatch):
    out = sent_texts(monkeypatch)
    mk_job(5)
    notify.alert("safe", SAFE, card_key="Untitled", level="ok", dedupe="safe:5:2", job_id=5, project_id=1)
    assert notify.flush() == 1
    assert out == ["✅ Untitled · TEST-PROJECT — safe to eject: 2 verified copies, 23 files, 10.2 GB"]
    for bad in ("⚠️", "Identity", "_UNRESOLVED", "clearance", "🛑"):
        assert bad not in out[0]


def test_completion_never_carries_a_warning_even_if_a_caller_passes_warn(env, monkeypatch):
    out = sent_texts(monkeypatch)
    mk_job(5)
    notify.alert("safe", SAFE + " Identity needs you: filed under _UNRESOLVED (no registered card).", card_key="Untitled", level="warn", job_id=5, project_id=1)
    notify.flush()
    assert len(out) == 1 and out[0].startswith("✅ ") and "⚠️" not in out[0]


def test_wording_of_a_big_fail(env, monkeypatch):
    out = sent_texts(monkeypatch)
    mk_job(5)
    notify.alert("copy_error", "No copy verified. Do not format the card.", card_key="A001", level="bad", dedupe="failed:5", job_id=5, project_id=1)
    notify.alert("source_mismatch", "The card holds 2 file(s) this job has not copied yet.", card_key="A002", level="bad", dedupe="srcmm:5", job_id=5, project_id=1)
    assert notify.flush() == 2
    assert out[0] == "❌ A001 · TEST-PROJECT\nNo copy verified. Do not format the card.\nNext step: Do not format the card. Open DIT+ and run the copy again."
    assert out[1].startswith("❌ A002 · TEST-PROJECT\n") and "Next step:" in out[1] and "⚠️" not in out[1] + out[0]


def test_every_fail_kind_has_a_next_step():
    for k in notify.TG_FAILS | notify.TG_FAILS_IF_BAD:
        assert notify.FAIL_NEXT.get(k), k


def test_the_owner_s_screenshot_sends_nothing_but_the_completion(env, monkeypatch):
    """17:40 / 18:29 / 12:45: 'Untitled' with an identity note, 'Copying anyway', 'ONE COPY ONLY', 'Copy B drive is not connected'. Only the completion goes out."""
    out = sent_texts(monkeypatch)
    mk_job(5)
    notify.alert("unresolved_identity", "Copying anyway into _UNRESOLVED: no registered card. Choose the camera on the page to file it (no re-copy).", card_key="Untitled", level="warn", job_id=5)
    notify.alert("one_copy", "ONE COPY ONLY - Copy B drive (STUDIO-ARCHIVE-B) is not connected. Not safe to eject or format yet.", card_key="Untitled", level="bad", dedupe="onecopy:5", job_id=5)
    notify.alert("drive_missing", "Copy B drive STUDIO-ARCHIVE-B is not connected.", card_key="STUDIO-ARCHIVE-B", level="warn", dedupe="drivemissing:1:B")
    notify.alert("safe", SAFE, card_key="Untitled", level="ok", dedupe="safe:5:2", job_id=5, project_id=1)
    notify.flush()
    assert out == ["✅ Untitled · TEST-PROJECT — safe to eject: 2 verified copies, 23 files, 10.2 GB"]
    assert db.one("SELECT COUNT(*) n FROM alert WHERE tg_state='off'")["n"] == 3                 # all three are still in the bell


def test_same_offload_is_sent_once(env, monkeypatch):
    out = sent_texts(monkeypatch)
    mk_job(5)
    assert notify.alert("safe", SAFE, card_key="Untitled", level="ok", dedupe="safe:5:2", job_id=5, project_id=1)
    notify.flush()
    db.run("UPDATE alert SET active=0")                          # the alert was dismissed, then the job settles again and raises it afresh
    notify.alert("safe", SAFE, card_key="Untitled", level="ok", dedupe="safe:5:2", job_id=5, project_id=1)
    notify.flush()
    assert len(out) == 1


def test_same_card_offloaded_again_is_not_sent_again(env, monkeypatch):
    """The real 2026-11-10/11 case: one physical card (same id, 23 files, 10.2 GB) was offloaded as three separate jobs; each had its own dedupe key and went out."""
    out = sent_texts(monkeypatch)
    for jid in (5, 6, 7):
        mk_job(jid)
        notify.alert("safe", SAFE, card_key="Untitled", level="ok", dedupe="safe:%d:2" % jid, job_id=jid, project_id=1)
        notify.flush()
    assert len(out) == 1
    assert db.one("SELECT COUNT(*) n FROM alert WHERE kind='safe'")["n"] == 3                    # all three are in the bell


def test_a_different_card_or_different_content_is_sent(env, monkeypatch):
    out = sent_texts(monkeypatch)
    mk_job(5); mk_job(6, uuid="OTHER-CARD"); mk_job(7, files=24)
    for jid in (5, 6, 7):
        notify.alert("safe", SAFE, card_key="Untitled", level="ok", dedupe="safe:%d:2" % jid, job_id=jid, project_id=1)
        notify.flush()
    assert len(out) == 3


def test_same_failure_not_sent_twice_but_a_new_one_is(env, monkeypatch):
    out = sent_texts(monkeypatch)
    for i in range(3):
        notify.alert("copy_error", "Copy error: disk read failed", card_key="A001", level="bad", dedupe="err:%d" % i, job_id=1)
        notify.flush()
    notify.alert("copy_error", "Copy error: other problem", card_key="A001", level="bad", dedupe="err:9", job_id=1)
    notify.flush()
    assert len(out) == 2


def test_rows_queued_under_the_old_tiers_are_dropped_not_sent(env, monkeypatch):
    out = sent_texts(monkeypatch)
    db.run("INSERT INTO alert(dedupe,card_key,kind,level,text,created,tg_state) VALUES('x','Untitled','one_copy','bad','ONE COPY ONLY','2026-11-11T12:00:00','pending')")
    assert notify.flush() == 0 and out == []
    assert db.one("SELECT tg_state FROM alert WHERE dedupe='x'")["tg_state"] == "off"


def test_everything_mode_keeps_the_old_format_and_sends_what_was_allowed(env, monkeypatch):
    out = sent_texts(monkeypatch)
    db.set_setting("telegram_mode", "everything")
    notify.alert("one_copy", "ONE COPY ONLY - x", card_key="Untitled", level="bad", dedupe="a")
    notify.flush()
    assert out == ["🛑 2T5 DIT+ · Untitled\nONE COPY ONLY - x"]


def test_both_macs_default_to_the_tier_set():
    assert config.DEFAULTS["telegram_mode"] == "important"


def test_status_reports_the_mode(env):
    assert notify.status()["mode"] == "important"
    db.set_setting("telegram_mode", "everything")
    assert notify.status()["mode"] == "everything"
