"""Slate and review fields a person types on a clip: scene, shot, take, episode, flag (circled), label, rating, caption, comment.
They live in the clip record under "user": {field: {"v": value, "ts": stamp, "by": slot}}. Newest edit wins PER FIELD (the stamp is the dual-active
stamp, strictly increasing per row), so two people editing different fields never overwrite each other. A fresh probe of the file keeps them."""
from __future__ import annotations
import json, re
from . import db, dual, node

FIELDS = ("scene", "shot", "take", "roll", "camera", "episode", "flag", "circled", "label", "rating", "caption", "comment", "wild", "roomtone", "falsestart", "tc", "mos", "angle", "lane", "bound_angle", "soft")
PLACEMENT_FIELDS = ("angle", "lane", "bound_angle", "soft")     # `soft` = "1": the placement came from adding / dropping a folder onto a track (the clip sits on it and binds the track to its device) and is NOT a hand lock. A HAND placement on a track (SYNC+ / DIT+ Sync lanes): present = locked against automatic sorting, cleared = automatic. Never mirrored to a linked clip.
BOOL_FIELDS = ("flag", "circled", "wild", "roomtone", "falsestart", "mos")
SHARED_WITH_PAIR = ("scene", "shot", "take", "episode", "flag", "circled", "label", "rating", "caption", "comment", "wild", "roomtone", "falsestart")   # an edit on a sound clip also lands on its linked video clips, and back
LABELS = ["Red", "Orange", "Yellow", "Green", "Blue", "Purple", "Pink", "Grey"]
CAPTION_MAX = 2000


def get(m, field, default=""):
    v = ((m or {}).get("user") or {}).get(field)
    return default if v is None or v.get("v") in (None, "") else v["v"]


def get_own(m, field, default=""):
    """Like get(), but ignores values that were only COPIED here from a linked clip (mirrored): the sound/video matching must not use its own result as evidence."""
    v = ((m or {}).get("user") or {}).get(field)
    return default if v is None or v.get("m") or v.get("v") in (None, "") else v["v"]


def merge(a, b):
    """Two 'user' dicts -> one: per field a person's entry beats a slate reading beats an agent's value whatever the stamps say, then the newer stamp
    (ties: the higher author slot, so both Macs choose the same). Same rule as the Mac-to-Mac merge (dual.entry_key)."""
    out = dict(a or {})
    for k, e in (b or {}).items():
        cur = out.get(k)
        if cur is None or dual.entry_key(e) > dual.entry_key(cur):
            out[k] = e
    return out


ALIASES = {}                                        # `circled` (the circled take, what editors receive) and `flag` (attention) are two separate fields since 2026-11-08


def canon(fields):
    """Field names as stored (no aliases any more); kept so callers need not change."""
    return {ALIASES.get(k, k): v for k, v in (fields or {}).items()}


def circled(m, recorder=None):
    """Is this clip a circled take? The typed `circled` field is the one editable answer and wins when a person has set it (true or false); only when nobody has typed it does the
    recorder's own iXML CIRCLED flag count (read-only, `recorder` or the clip's sound flags). The attention `flag` is never a circled take."""
    e = ((m or {}).get("user") or {}).get("circled")
    if e is not None and e.get("v") is not None:
        return bool(e["v"])
    if recorder is None:
        recorder = (((m or {}).get("sound") or {}).get("flags") or {}).get("circled")
    return bool(recorder)


def clean(field, value):
    field = ALIASES.get(field, field)
    if field not in FIELDS:
        raise ValueError("unknown clip field %s" % field)
    if field in BOOL_FIELDS:
        return bool(value) and str(value).lower() not in ("0", "false", "no")
    if field == "tc":
        v = str(value or "").strip()
        if v and not re.fullmatch(r"\d{1,2}[:;]\d{2}[:;]\d{2}[:;]\d{2,3}", v):
            raise ValueError("timecode looks like 01:02:03:04")
        return v
    if field in PLACEMENT_FIELDS:
        v = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
        if len(v) > 120 or any(ord(c) < 32 for c in v):
            raise ValueError("a track name is at most 120 characters, without control characters")
        return v
    if field == "rating":
        if value in (None, ""):
            return 0
        r = int(value)
        if not 0 <= r <= 5:
            raise ValueError("rating is 0 to 5")
        return r
    if field == "label":
        if value in (None, "", "No Label"):
            return ""
        if value not in LABELS:
            raise ValueError("label must be one of: " + ", ".join(LABELS))
        return value
    v = str(value if value is not None else "").strip()
    if len(v) > CAPTION_MAX:
        raise ValueError("text too long (%d characters at most)" % CAPTION_MAX)
    return v


def set_fields(job_id, rel, fields, ts=None, _mirror=True):
    """Edit one or more fields of a clip. Returns the clip's 'user' dict. `ts` is for replaying an edit made elsewhere (the newest still wins).
    A clip that is linked to sound / video clips (dit/avsync.py) passes the shared fields on to them with the same stamp, and the matching is woken (a scene/take/timecode
    edit can change a match)."""
    fields = canon(fields)
    user = _set(job_id, rel, fields, ts)
    try:
        from . import avsync
        if _mirror:
            shared = {k: v for k, v in fields.items() if k in SHARED_WITH_PAIR}
            if shared:
                idx = avsync.link_index()
                k = (int(job_id), rel)
                info = idx["video"].get(k) or idx["sound"].get(k)
                for lk in (info or {}).get("links", []):
                    o = lk["other"]
                    if db.one("SELECT 1 FROM clip WHERE job_id=? AND rel=?", (o["job_id"], o["rel"])):
                        _set(o["job_id"], o["rel"], shared, user.get(next(iter(shared)), {}).get("ts"), mirrored=True)
        avsync.kick()
    except Exception:
        pass
    return user


def other_mac_note(job_ids):
    """{} normally. When a clip was offloaded on the OTHER Mac, an edit saved here stays on this Mac (only a Mac's own clips are sent to the other one): say so in plain words."""
    try:
        if node.slot() >= 0 and any(node.slot_of(int(j)) != node.slot() for j in job_ids):
            return {"other_mac": True, "note": "Saved on this Mac only. This clip was offloaded on the other Mac, which will not receive the change."}
    except Exception:
        pass
    return {}


def _set(job_id, rel, fields, ts=None, mirrored=False):
    def fn(m):
        user = dict(m.get("user") or {})
        new = {}
        for k, v in fields.items():
            cur = user.get(k) or {}
            new[k] = {"v": clean(k, v), "ts": ts or dual.stamp(cur.get("ts") if cur.get("ts") else None), "by": max(node.slot(), 0)}
            if mirrored:
                new[k]["m"] = 1
        m["user"] = merge(user, new)
    return db.update_meta(job_id, rel, fn)["user"]
