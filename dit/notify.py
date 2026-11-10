"""Warnings: always on the page (alert table), and ALSO to the dedicated DIT Telegram bot.

* send-only: this module never reads Telegram updates, takes no commands;
* token + chat id come from the Telegram env file (DIT_TELEGRAM_ENV) (DIT_TG_TOKEN, DIT_TG_CHAT_ID, mode 600), never from code,
  never logged; until that file exists (or while offline) messages stay queued in the DB and go out in order when they can;
* TIERS (2026-11-10): Telegram gets only completions (offload verified, day closed, card formatted, report built) and big fails (copy failed, verify/MHL
  mismatch, drive unplugged or full mid-copy, server down, sync broken over 30 min). Everything else stays in the alert bell. Setting `telegram_mode`:
  "important" (default) or "everything". See tg_tier() / wants_telegram();
* one message per event, grouped per card via the dedupe key: the same condition never alerts twice while it is active;
* a backlog of more than 5 queued messages goes out as ONE digest.
"""
from __future__ import annotations
import json, logging, os, threading, time, urllib.request, urllib.parse
from . import config, db

log = logging.getLogger("dit.notify")
_wake = threading.Event()
_flush_lock = threading.Lock()
_stats = {"configured": False, "last_ok": None, "last_error": None}


# ---- which alerts go to Telegram
# Every alert is always in the app's alert bell. Telegram carries only COMPLETIONS and BIG FAILS unless the setting `telegram_mode` is "everything".
TG_COMPLETIONS = frozenset({
    "safe",              # an offload done and verified (two verified copies)
    "day_summary",       # a day closed
    "card_formatted",    # a card formatted
    "report_built",      # a report built because he asked for it
    "locate",            # the object finder's summary at the end of a range or when its queue empties (spec 4.8)
})
TG_FAILS = frozenset({
    "card_halted", "blocked",                    # the copy stopped
    "mhl_failed", "source_mismatch",             # MHL / source mismatch
    "done_job_incomplete",                       # a job marked done that is not
    "one_copy", "drive_missing", "card_removed",  # a drive or the card unplugged mid-copy
    "internal_full",                             # the Mac's disk full
    "server_down", "sync_broken",                # the server unreachable / replication broken for more than 30 min
})
TG_FAILS_IF_BAD = frozenset({"copy_error", "verification_failed"})   # a soft Drive-copy (role D) failure is level 'warn' and stays in the bell
MODES = ("important", "everything")


def tg_tier(kind, level):
    """'completion' | 'fail' | 'bell': the tier of one alert. Pure; the tier mapping the tests pin."""
    if kind in TG_COMPLETIONS:
        return "completion"
    if kind in TG_FAILS or (kind in TG_FAILS_IF_BAD and level == "bad"):
        return "fail"
    return "bell"


def wants_telegram(kind, level, mode=None):
    """Should this alert be sent to Telegram under `mode`? 'everything' sends every alert the caller allowed; anything else (the default) only completions and big fails."""
    if mode == "everything":
        return True
    return tg_tier(kind, level) != "bell"


def alert(kind, text, card_key=None, level="warn", dedupe=None, job_id=None, project_id=None, telegram=True):
    """Record an alert. Returns the id, or None when the same condition is already active (dedupe)."""
    if dedupe:
        if db.one("SELECT id FROM alert WHERE dedupe=? AND active=1", (dedupe,)):
            return None
    if telegram:
        t, _c = creds()
        # with a Telegram bot set up, only the tiers above go to it; without one (a fresh install) the alert still goes to Notification Center as before
        if t and not wants_telegram(kind, level, db.get_setting("telegram_mode", "important")):
            telegram = False
    aid = db.run("INSERT INTO alert(dedupe,card_key,kind,level,text,created,tg_state,job_id,project_id) VALUES(?,?,?,?,?,?,?,?,?)",
                 (dedupe, card_key, kind, level, text, db.now(), "pending" if telegram else "off", job_id, project_id))
    _wake.set()
    return aid


def resolve(dedupe):
    if dedupe:
        db.run("UPDATE alert SET active=0 WHERE dedupe=? AND active=1", (dedupe,))


def resolve_job(job_id, kinds=None):
    if kinds:
        db.run("UPDATE alert SET active=0 WHERE job_id=? AND active=1 AND kind IN (%s)" % ",".join("?" * len(kinds)), [job_id] + list(kinds))
    else:
        db.run("UPDATE alert SET active=0 WHERE job_id=? AND active=1", (job_id,))


def creds():
    e = config.load_env_file(config.SECRETS)
    t, c = e.get("DIT_TG_TOKEN"), e.get("DIT_TG_CHAT_ID")
    return (t, c) if t and c else (None, None)


def status():
    t, c = creds()
    q = db.one("SELECT COUNT(*) n FROM alert WHERE tg_state='pending'")["n"]
    return {"configured": bool(t), "channel": "telegram" if t else "mac", "mode": db.get_setting("telegram_mode", "important"), "queued": q, "last_ok": _stats["last_ok"], "last_error": _stats["last_error"]}


def _post(token, chat, text):
    url = "%s/bot%s/sendMessage" % (config.TELEGRAM_API.rstrip("/"), token)
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15) as r:
        body = json.loads(r.read().decode())
    return bool(body.get("ok"))


ICON = {"info": "ℹ️", "ok": "✅", "warn": "⚠️", "bad": "🛑"}


def _fmt(a):
    head = "%s 2T5 DIT+%s" % (ICON.get(a["level"], ""), (" · " + a["card_key"]) if a["card_key"] else "")
    return head + "\n" + a["text"]


def flush():
    """Send what is queued. Returns number sent. Safe to call any time; no-ops when not configured or offline."""
    with _flush_lock:
        return _flush()


DIGEST_CHARS = 3500            # Telegram refuses a message over 4096 characters; stay well under


def _digest_lines(rows):
    return ["%s%s %s%s" % ("🛑 " if r["level"] == "bad" else "", r["created"][11:16], (r["card_key"] + ": ") if r["card_key"] else "", r["text"].split("\n")[0][:110]) for r in rows]


def _digest_chunks(rows):
    """Split queued rows into digest messages. Every row is listed in exactly one message: [(rows, body), ...]. Problems ('bad') come first."""
    ordered = sorted(rows, key=lambda r: (r["level"] != "bad", r["id"]))
    lines = _digest_lines(ordered)
    chunks, cur, cur_len = [], [], 0
    for r, ln in zip(ordered, lines):
        if cur and cur_len + len(ln) + 1 > DIGEST_CHARS:
            chunks.append(cur); cur, cur_len = [], 0
        cur.append((r, ln)); cur_len += len(ln) + 1
    if cur:
        chunks.append(cur)
    out = []
    for i, ch in enumerate(chunks):
        head = "📬 2T5 DIT+: %d message%s queued while offline%s\n" % (len(rows), "" if len(rows) == 1 else "s", (" (part %d of %d)" % (i + 1, len(chunks))) if len(chunks) > 1 else "")
        out.append(([r for r, _ in ch], head + "\n".join(ln for _, ln in ch)))
    return out


def _flush():
    t, c = creds()
    _stats["configured"] = bool(t)
    if not t:
        return _flush_mac()
    rows = db.q("SELECT * FROM alert WHERE tg_state='pending' ORDER BY (level='bad') DESC, id LIMIT 50")
    if not rows:
        return 0
    sent = 0
    try:
        if len(rows) > 5:
            for chunk_rows, body in _digest_chunks(rows):           # an alert is marked sent only when the message that LISTS it went out
                if not _post(t, c, body):
                    break
                for r in chunk_rows:
                    db.run("UPDATE alert SET tg_state='sent', tg_sent=? WHERE id=?", (db.now(), r["id"]))
                sent += len(chunk_rows)
        else:
            for r in rows:
                if _post(t, c, _fmt(r)):
                    db.run("UPDATE alert SET tg_state='sent', tg_sent=? WHERE id=?", (db.now(), r["id"]))
                    sent += 1
                    time.sleep(1.1)
        _stats["last_ok"], _stats["last_error"] = db.now(), None
    except Exception as e:                    # offline, DNS, 4xx/5xx: keep queued; the class name only (a URL would carry the token)
        for r in rows:
            db.run("UPDATE alert SET tg_tries=tg_tries+1 WHERE id=? AND tg_state='pending'", (r["id"],))
        _stats["last_error"] = type(e).__name__
    return sent


def _flush_mac():
    """No Telegram bot set up (a fresh install): the alert goes to Notification Center instead (dit/macnotify.py). If macOS refuses it (no desktop session,
    notifications switched off), the alert is left on the page only; it is never retried every 30 seconds."""
    if os.environ.get("DIT_NO_MACOS_NOTIFY"):
        return 0
    from . import macnotify
    limit = 20                                                       # flush_pending shows at most this many per pass; the rest stay queued for the next pass
    tried = [r["id"] for r in db.q("SELECT id FROM alert WHERE tg_state IN ('pending','mac_pending') ORDER BY id LIMIT ?", (limit,))]
    n = macnotify.flush_pending(db, limit=limit)
    for i in tried:                                                  # only an alert macOS was actually asked to show and refused goes to the page
        db.run("UPDATE alert SET tg_state='page_only' WHERE id=? AND tg_state='pending'", (i,))
    return n


_stop = threading.Event()


def _loop():
    while not _stop.is_set():
        _wake.wait(timeout=30)
        _wake.clear()
        try:
            flush()
        except Exception:
            log.exception("telegram loop")


def start():
    _stop.clear()
    t = threading.Thread(target=_loop, daemon=True, name="dit-telegram")
    t.start()
    return t


def stop():
    _stop.set(); _wake.set()
