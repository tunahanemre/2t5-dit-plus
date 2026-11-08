"""Warnings: always on the page (alert table), and ALSO to the dedicated DIT Telegram bot.

* send-only: this module never reads Telegram updates, takes no commands;
* token + chat id come from ~/.private-config/dit-telegram.env (DIT_TG_TOKEN, DIT_TG_CHAT_ID, mode 600), never from code,
  never logged; until that file exists (or while offline) messages stay queued in the DB and go out in order when they can;
* one message per event, grouped per card via the dedupe key: the same condition never alerts twice while it is active;
* a backlog of more than 5 queued messages goes out as ONE digest.
"""
from __future__ import annotations
import json, logging, threading, time, urllib.request, urllib.parse
from . import config, db

log = logging.getLogger("dit.notify")
_wake = threading.Event()
_flush_lock = threading.Lock()
_stats = {"configured": False, "last_ok": None, "last_error": None}


def alert(kind, text, card_key=None, level="warn", dedupe=None, job_id=None, project_id=None, telegram=True):
    """Record an alert. Returns the id, or None when the same condition is already active (dedupe)."""
    if dedupe:
        if db.one("SELECT id FROM alert WHERE dedupe=? AND active=1", (dedupe,)):
            return None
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
    return {"configured": bool(t), "queued": q, "last_ok": _stats["last_ok"], "last_error": _stats["last_error"]}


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


def _flush():
    t, c = creds()
    _stats["configured"] = bool(t)
    if not t:
        return 0
    rows = db.q("SELECT * FROM alert WHERE tg_state='pending' ORDER BY id LIMIT 50")
    if not rows:
        return 0
    sent = 0
    try:
        if len(rows) > 5:
            body = "📬 2T5 DIT+: %d messages queued while offline\n" % len(rows) + "\n".join(
                "%s %s%s" % (r["created"][11:16], (r["card_key"] + ": ") if r["card_key"] else "", r["text"].split("\n")[0][:110]) for r in rows[:25])
            if _post(t, c, body):
                for r in rows:
                    db.run("UPDATE alert SET tg_state='sent', tg_sent=? WHERE id=?", (db.now(), r["id"]))
                sent = len(rows)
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
