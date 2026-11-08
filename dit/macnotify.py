"""macOS Notification Center delivery for alerts, so people without a Telegram bot still hear about a problem.  NEW MODULE, NOT WIRED.

Replaces dit/notify.py's Telegram path for outside users (Telegram stays an optional extra). Same alert rows, same queue:
`flush_pending()` takes the rows whose tg_state is 'pending' (or the new 'mac_pending'), shows each one with `display notification`
through /usr/bin/osascript, and marks it 'mac_sent'. Nothing is sent over the network.

Safety:
  * the text goes to osascript as an ARGUMENT (`on run argv`), never spliced into AppleScript source, so a drive named  x" & (do shell script ...) & "  is only text;
  * title/body are cut to a sane length; control characters are removed;
  * a failure (no GUI session when the launchd job runs headless, notifications switched off for Script Editor/osascript) is reported by
    the return value and the alert stays visible on the page: this module never raises into the offload path;
  * `runner` is injectable so the tests never pop a real notification.

Wiring: see packaging/WIRING.md (notify.alert default telegram=False, a call to flush_pending() from the notify loop).
"""
from __future__ import annotations
import re, subprocess

OSASCRIPT = "/usr/bin/osascript"
SCRIPT = ('on run argv\n'
          'display notification (item 2 of argv) with title (item 1 of argv) subtitle (item 3 of argv)\n'
          'end run')
SOUND_SCRIPT = ('on run argv\n'
                'display notification (item 2 of argv) with title (item 1 of argv) subtitle (item 3 of argv) sound name (item 4 of argv)\n'
                'end run')
LEVEL_TITLE = {"info": "2T5 DIT+", "ok": "2T5 DIT+ - done", "warn": "2T5 DIT+ - check this", "bad": "2T5 DIT+ - problem"}
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean(s, limit):
    s = _CTRL.sub(" ", str(s or "")).strip().lstrip("-").strip() or " "      # a leading "-" would be read as an osascript option
    return s if len(s) <= limit else s[: limit - 1] + "…"


def notify(title, text, subtitle="", sound=None, runner=None, timeout=10):
    """Show one notification. Returns True when osascript exited 0. Never raises."""
    args = [clean(title, 80), clean(text, 220), clean(subtitle, 80)]
    script = SCRIPT
    if sound:
        args.append(clean(sound, 30)); script = SOUND_SCRIPT
    cmd = [OSASCRIPT]
    for line in script.split("\n"):
        cmd += ["-e", line]
    cmd += args                      # extra arguments after the -e lines arrive in `argv`
    try:
        if runner:
            return bool(runner(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0
    except Exception:
        return False


def format_alert(a):
    """alert row (dict or sqlite Row) -> (title, text, subtitle, sound)."""
    level = a["level"] if a["level"] in LEVEL_TITLE else "info"
    sound = "Basso" if level == "bad" else None
    return LEVEL_TITLE[level], a["text"].split("\n")[0], (a["card_key"] or ""), sound


def flush_pending(db, runner=None, limit=20):
    """Show queued alerts. `db` is dit.db (q, run, now). Returns the number shown. A digest replaces more than 5 at once."""
    rows = db.q("SELECT * FROM alert WHERE tg_state IN ('pending','mac_pending') ORDER BY id LIMIT ?", (limit,))
    if not rows:
        return 0
    shown = 0
    if len(rows) > 5:
        ok = notify("2T5 DIT+", "%d messages waited while you were away. Open DIT+ to read them." % len(rows), runner=runner)
        if ok:
            for r in rows:
                db.run("UPDATE alert SET tg_state='mac_sent', tg_sent=? WHERE id=?", (db.now(), r["id"]))
            shown = len(rows)
        return shown
    for r in rows:
        if notify(*format_alert(r), runner=runner):
            db.run("UPDATE alert SET tg_state='mac_sent', tg_sent=? WHERE id=?", (db.now(), r["id"]))
            shown += 1
    return shown
