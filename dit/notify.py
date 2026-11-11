"""Warnings: always on the page (alert table), and ALSO to the dedicated DIT Telegram bot.

* send-only: this module never reads Telegram updates, takes no commands;
* token + chat id come from the Telegram env file (DIT_TELEGRAM_ENV) (DIT_TG_TOKEN, DIT_TG_CHAT_ID, mode 600), never from code,
  never logged; until that file exists (or while offline) messages stay queued in the DB and go out in order when they can;
* TIERS: Telegram gets exactly two things.
  (a) "✅ <card> · <project> — safe to eject: 2 verified copies, N files, X GB", once per offload, never with an identity or clearance note;
  (b) "❌ ..." for a big fail: a copy or verify failure, a checksum / MHL mismatch, a card read error, an offload stopped with data at risk, with the next step.
  Everything else (a drive not connected, "one copy only" while the second drive is awaited, identity / _UNRESOLVED, copying anyway, clearance, day closed,
  card formatted, reports, sync) stays in the app's alert bell. Setting `telegram_mode`: "important" (default) or "everything" (the old, chatty format).
  See tg_tier() / wants_telegram() / tg_message();
* never twice: the same completion for the same card (same card id, files, bytes, project) or the same failure text within an hour is not queued again (_tg_duplicate);
* one message per event, grouped per card via the dedupe key: the same condition never alerts twice while it is active;
* a backlog of more than 5 queued messages goes out as ONE digest.
"""
from __future__ import annotations
import datetime, json, logging, os, threading, time, urllib.request, urllib.parse
from . import config, db

log = logging.getLogger("dit.notify")
_wake = threading.Event()
_flush_lock = threading.Lock()
_stats = {"configured": False, "last_ok": None, "last_error": None}


# ---- which alerts go to Telegram
# Every alert is always in the app's alert bell. Telegram carries only COMPLETIONS and BIG FAILS unless the setting `telegram_mode` is "everything".
TG_COMPLETIONS = frozenset({
    "safe",              # an offload done and verified (two verified copies): the ONE completion
})
TG_FAILS = frozenset({
    "card_halted", "blocked",                    # the copy stopped with data at risk
    "mhl_failed", "source_mismatch",             # MHL / source checksum mismatch
    "done_job_incomplete",                       # a job marked done that is not
    "card_removed",                              # the card stopped reading mid-copy
})
TG_FAILS_IF_BAD = frozenset({"copy_error", "verification_failed"})   # a soft Drive-copy (role D) failure is level 'warn' and stays in the bell
MODES = ("important", "everything")
FAIL_NEXT = {                                    # the next step printed under each failure
    "copy_error": "Do not format the card. Open DIT+ and run the copy again.",
    "verification_failed": "Do not format the card. Open DIT+ and verify or copy again.",
    "mhl_failed": "Do not format the card. Open DIT+ and write the MHL again before trusting the copies.",
    "source_mismatch": "Do not format the card. Connect the backup drives so the remaining files are copied.",
    "card_halted": "Do not format the card. Check the card and reader, then restart the copy in DIT+.",
    "blocked": "Do not format the card. Open DIT+ to see why it stopped.",
    "done_job_incomplete": "Do not format the card. Open DIT+ and check this job.",
    "card_removed": "Plug the card back in. The copy resumes by itself and redoes only unfinished files.",
}
FAIL_WINDOW_S = 3600                             # an identical failure text for the same card is not sent again within this time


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


def _project_name(a):
    pid = a.get("project_id")
    if not pid and a.get("job_id"):
        j = db.one("SELECT project_id FROM job WHERE id=?", (a["job_id"],))
        pid = j and j["project_id"]
    p = db.one("SELECT name FROM project WHERE id=?", (pid,)) if pid else None
    return p["name"] if p else None


def tg_message(a):
    """The Telegram wording of one alert row (kind, level, text, card_key, project_id, job_id) in the default 'important' mode. Pure apart from the project-name lookup.
    Completion: '✅ <card> · <project> — safe to eject: 2 verified copies, 23 files, 10.2 GB'. Fail: '❌ <card> · <project>' then the plain text and 'Next step: ...'.
    Never a ⚠️ and never a note about identity or clearance: those stay in the app."""
    card, proj = (a.get("card_key") or "").strip(), _project_name(a)
    who = " · ".join(x for x in (card, proj) if x)
    tier = tg_tier(a["kind"], a["level"])
    if tier == "completion":
        body = a["text"].strip().split("\n")[0].rstrip(".")
        body = body[:1].lower() + body[1:]
        return "✅ %s%s" % ((who + " — ") if who else "", body)
    nxt = FAIL_NEXT.get(a["kind"], "Open DIT+ and check this card before formatting it.")
    return "❌ %s\n%s\nNext step: %s" % (who or "2T5 DIT+", a["text"].strip(), nxt)


def _tg_duplicate(kind, card_key, text, job_id, project_id):
    """True when this Telegram message was already queued or sent: a completion for the same offload (same job) or for the same card content (same card id, files, bytes,
    project) again, or the same failure text for the same card within FAIL_WINDOW_S. Looked up in the alert history, which both Macs share by replication."""
    live = ("pending", "sent", "replica")
    if tg_tier(kind, "bad") == "completion":
        if job_id and db.one("SELECT 1 FROM alert WHERE kind=? AND job_id=? AND tg_state IN (?,?,?)", (kind, job_id) + live):
            return True
        j = db.one("SELECT source_uuid, total_files, total_bytes, project_id FROM job WHERE id=?", (job_id,)) if job_id else None
        if j and j["source_uuid"]:
            return bool(db.one("SELECT 1 FROM alert a JOIN job x ON x.id=a.job_id WHERE a.kind=? AND a.tg_state IN (?,?,?) AND x.source_uuid=? AND x.total_files=? AND x.total_bytes=? "
                               "AND x.project_id=? AND a.job_id<>?", (kind,) + live + (j["source_uuid"], j["total_files"], j["total_bytes"], j["project_id"], job_id)))
        return bool(db.one("SELECT 1 FROM alert WHERE kind=? AND card_key IS ? AND text=? AND tg_state IN (?,?,?)", (kind, card_key, text) + live))
    since = (datetime.datetime.now() - datetime.timedelta(seconds=FAIL_WINDOW_S)).strftime("%Y-%m-%dT%H:%M:%S")
    return bool(db.one("SELECT 1 FROM alert WHERE kind=? AND card_key IS ? AND text=? AND created>=? AND tg_state IN (?,?,?)", (kind, card_key, text, since) + live))


def alert(kind, text, card_key=None, level="warn", dedupe=None, job_id=None, project_id=None, telegram=True):
    """Record an alert. Returns the id, or None when the same condition is already active (dedupe)."""
    if dedupe:
        if db.one("SELECT id FROM alert WHERE dedupe=? AND active=1", (dedupe,)):
            return None
    if telegram:
        t, _c = creds()
        # with a Telegram bot set up, only the tiers above go to it; without one (a fresh install) the alert still goes to Notification Center as before
        mode = db.get_setting("telegram_mode", "important")
        if t and not wants_telegram(kind, level, mode):
            telegram = False
        elif t and mode != "everything" and _tg_duplicate(kind, card_key, text, job_id, project_id):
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
    mode = db.get_setting("telegram_mode", "important")
    if mode != "everything":                   # queued before an upgrade, under an older tier set: no longer a Telegram message, the bell keeps it
        for r in [r for r in rows if not wants_telegram(r["kind"], r["level"], mode)]:
            db.run("UPDATE alert SET tg_state='off' WHERE id=? AND tg_state='pending'", (r["id"],))
        rows = [r for r in rows if wants_telegram(r["kind"], r["level"], mode)]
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
                if _post(t, c, _fmt(r) if mode == "everything" else tg_message(r)):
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
