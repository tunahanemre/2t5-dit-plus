"""Slate and review fields a person types on a clip: scene, shot, take, episode, flag (circled), label, rating, caption, comment.
They live in the clip record under "user": {field: {"v": value, "ts": stamp, "by": slot}}. Newest edit wins PER FIELD (the stamp is the dual-active
stamp, strictly increasing per row), so two people editing different fields never overwrite each other. A fresh probe of the file keeps them."""
from __future__ import annotations
import json
from . import db, dual, node

FIELDS = ("scene", "shot", "take", "episode", "flag", "label", "rating", "caption", "comment")
LABELS = ["Red", "Orange", "Yellow", "Green", "Blue", "Purple", "Pink", "Grey"]
CAPTION_MAX = 2000


def get(m, field, default=""):
    v = ((m or {}).get("user") or {}).get(field)
    return default if v is None or v.get("v") in (None, "") else v["v"]


def merge(a, b):
    """Two 'user' dicts -> one: per field the entry with the newer stamp (ties: the higher author slot, so both Macs choose the same)."""
    out = dict(a or {})
    for k, e in (b or {}).items():
        cur = out.get(k)
        if cur is None or (e.get("ts") or "", e.get("by") or 0) > (cur.get("ts") or "", cur.get("by") or 0):
            out[k] = e
    return out


def clean(field, value):
    if field not in FIELDS:
        raise ValueError("unknown clip field %s" % field)
    if field == "flag":
        return bool(value) and str(value).lower() not in ("0", "false", "no")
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


def set_fields(job_id, rel, fields, ts=None):
    """Edit one or more fields of a clip. Returns the clip's 'user' dict. `ts` is for replaying an edit made elsewhere (the newest still wins)."""
    c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
    if not c:
        raise KeyError("no such clip")
    m = json.loads(c["meta_json"] or "{}")
    user = dict(m.get("user") or {})
    new = {}
    for k, v in fields.items():
        cur = user.get(k) or {}
        new[k] = {"v": clean(k, v), "ts": ts or dual.stamp(cur.get("ts") if cur.get("ts") else None), "by": max(node.slot(), 0)}
    m["user"] = merge(user, new)
    db.run("UPDATE clip SET meta_json=? WHERE job_id=? AND rel=?", (json.dumps(m), job_id, rel))
    return m["user"]
