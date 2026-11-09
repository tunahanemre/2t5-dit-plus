"""Small shared helpers of the card-safety features (clearance, gap notes): name and text limits, the author stamp, the audit-before-row rule.
Limits are the spec's (2026-11-08, section 3.2): names 2-60, notes and reasons 500, titles 120."""
from __future__ import annotations
import hashlib, json, re
from . import db, role

NAME_MIN, NAME_MAX, NOTE_MAX, TITLE_MAX = 2, 60, 500, 120
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def clean_name(s):
    s = " ".join(str(s or "").split())
    if _CTRL.search(str(s or "")) or not (NAME_MIN <= len(s) <= NAME_MAX):
        raise ValueError("Names must be 2 to 60 characters, without control characters.")
    return s


def clean_names(names, maxn=2, minn=1):
    if isinstance(names, str):
        names = [names]
    out, seen = [], set()
    for n in names or []:
        if str(n or "").strip() == "":
            continue
        c = clean_name(n)
        if c.casefold() in seen:
            raise ValueError("The same name was given twice.")
        seen.add(c.casefold())
        out.append(c)
    if len(out) < minn:
        raise ValueError("Name who signs off." if minn else "A name is needed.")
    if len(out) > maxn:
        raise ValueError("At most %d names." % maxn)
    return out


def clean_text(s, maxlen=NOTE_MAX, minlen=0, what="note"):
    s = str(s or "").strip()
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", s):
        raise ValueError("The %s has characters that are not allowed." % what)
    if len(s) > maxlen:
        raise ValueError("The %s is too long (at most %d characters)." % (what, maxlen))
    if len(s) < minlen:
        raise ValueError("Write a %s of at least %d characters." % (what, minlen))
    return s


def host():
    try:
        return role.node_id()
    except Exception:
        return None


def stamps():
    from . import dual
    return db.now(), dual.now_utc()


def row_digest(row):
    """sha256 of the canonical row, carried by the audit line that is written BEFORE the row (spec 3.5)."""
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def is_fenced():
    try:
        return role.role() == "fenced"
    except Exception:
        return False


def read_only_reason():
    """None when this Mac may write card-safety records (primary, or a dual-active node); else the plain sentence for why not. A "cleared to format" signature
    must never be written on a standby, fenced or unconfigured Mac: it is the record that tells someone a card can be wiped."""
    try:
        r = role.role()
        if role.may_offload():
            return None
    except Exception:
        return None
    if r == "fenced":
        return "This Mac is fenced; do it on the active Mac."
    return "This Mac is not the primary (role: %s): it is read-only. Do it on the active Mac." % r


def entered_by(via):
    """' (entered by the dit agent)' for a row an agent wrote through the door, else ''."""
    if str(via or "").startswith("door:"):
        return " (entered by the %s agent)" % via.split(":", 1)[1]
    return ""
