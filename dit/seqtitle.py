"""Card-title sequence check (camera sequence warning). Pure functions; dit/gaps.py feeds them the jobs of one camera of one project and stores the explanations.

What it checks: cinema cameras (ARRI, RED, Blackmagic, Canon Cinema EOS, Sony Venice kind) name their cards in sequence per camera: A001, A002, A003... For one camera inside one
project the offloaded card titles must run on without a hole. A skipped title (A001, A002, A004: A003 is missing), a title that appears again on a different card, or a
counter that goes backwards raises ONE warning. The first card of a camera only sets the baseline.

What it never checks: GoPro, DSLR, mirrorless, drone and phone cameras (always skipped, even when the DIT renamed their cards), and any camera whose card titles are not
reel-like ("Untitled", "EOS_DIGITAL", "NO NAME"). A card that was cleared, formatted and reused comes back with the next reel number, which is simply the next title.
Clip numbers are NOT checked here (a new reel restarts its clip counter at C001; that is normal).
Information only: a warning never blocks an offload, a copy or a day close, and it never expires: only a typed reason explains it.
"""
from __future__ import annotations
import hashlib, json, re

CINEMA_FAMILIES = {"arri", "venice", "red", "bmd", "canon_cinema"}           # gaps.CLIPNAMES ids whose cards and clips are numbered by the camera itself
_NON_CINEMA = re.compile(r"gopro|hero\s?\d|\bgh\d|\bgx\d|dji|osmo|mavic|phantom|nikon|\bd\d{3,4}\b|iphone|samsung|pixel|lumix|fuji|\bx-?t\d|\bdslr|mirrorless|eos\s?(r\d|\d{2,4}d|rebel|m\d)|alpha|\ba[67]\w*\b|zv-?\w+", re.I)
_CINEMA_BRAND = re.compile(r"arri|alexa|amira|\bred\b|komodo|raptor|dsmc|blackmagic|ursa|pocket cinema|venice|canon\s*c\d{2,3}|cinema eos", re.I)
_TITLE = re.compile(r"^(?P<pre>(?:[A-Za-z]{1,5}[ _-])?[A-Za-z]{1,2})[ _-]?(?P<n>\d{2,4})$")
MAX_KEYS = 500


def eligible(family_id, brand, ambiguous=False):
    """True when this camera is a cinema camera whose card titles the camera numbers itself."""
    b = brand or ""
    if _NON_CINEMA.search(b):
        return False
    if family_id and not ambiguous:
        return family_id in CINEMA_FAMILIES
    return bool(_CINEMA_BRAND.search(b))


def parse_title(title):
    """'A003' -> {'pre': 'A', 'disp': 'A', 'n': 3, 'width': 3}; 'Untitled', 'EOS_DIGITAL', 'NO NAME' -> None."""
    m = _TITLE.match(str(title or "").strip())
    if not m:
        return None
    s = str(title).strip()
    return {"pre": re.sub(r"[^A-Z]", "", m.group("pre").upper()), "disp": s[:m.start("n")].upper(), "n": int(m.group("n")), "width": len(m.group("n"))}


def _name(ep, n):
    return "%s%0*d" % (ep["disp"], ep["width"], n)


def _ranges(missing):
    out, cur = [], []
    for n in missing:
        if cur and n == cur[-1] + 1:
            cur.append(n)
        else:
            if cur:
                out.append(cur)
            cur = [n]
    if cur:
        out.append(cur)
    return out


def _key(*parts):
    return json.dumps(list(parts), separators=(",", ":"), ensure_ascii=False)


def _gap(keys, first, last, count, labels, cks, before, after, text, explained):
    ex = [k for k in keys if k in explained]
    return {"kind": "title", "id": hashlib.sha1("".join(sorted(keys)).encode()).hexdigest()[:16], "keys": keys[:MAX_KEYS], "keys_truncated": len(keys) > MAX_KEYS, "from": first, "to": last, "count": count,
            "touches_cards": sorted(set(labels)), "touches_keys": sorted(set(cks)), "between": {"before": before, "after": after}, "hint": None, "text": text,
            "explained": explained[ex[0]] if ex and len(ex) == len(keys[:MAX_KEYS]) else None, "open_keys": [k for k in keys[:MAX_KEYS] if k not in explained]}


def title_gaps(norm, camera_label, entries, explained):
    """entries: [{ck, title, label}] of ONE camera of ONE project in shooting order (the same card offloaded twice is one entry). -> list of gap dicts (kind 'title')."""
    who = camera_label or "Camera"
    cur = {}                                   # prefix -> the epoch now running
    epochs, events, seen = [], [], set()
    for e in entries:
        p = parse_title(e.get("title"))
        if not p:
            continue
        sk = (e["ck"], p["pre"], p["n"])
        if sk in seen:
            continue
        seen.add(sk)
        ep = cur.get(p["pre"])
        new = {"pre": p["pre"], "disp": p["disp"], "width": p["width"], "nums": {p["n"]: e}, "first_ck": e["ck"]}
        if ep is None:
            cur[p["pre"]] = new
            epochs.append(new)
        elif p["n"] in ep["nums"]:                                         # the title again, on a different card: repeated, or the camera's counter was reset
            old = ep["nums"][p["n"]]
            k = _key("title", "repeat", norm, p["pre"], p["n"], e["ck"])
            events.append(_gap([k], _name(new, p["n"]), _name(new, p["n"]), 1, [e["label"], old["label"]], [e["ck"], old["ck"]], {"card": old["label"]}, {"card": e["label"]},
                               "%s: card title %s appeared again on a different card. The camera's reel counter may have been reset, or the card was renamed." % (who, _name(new, p["n"])), explained))
            cur[p["pre"]] = new
            epochs.append(new)
        elif p["n"] < min(ep["nums"]):                                     # lower than where this camera started: the counter went backwards
            top = max(ep["nums"])
            k = _key("title", "back", norm, p["pre"], p["n"], e["ck"])
            events.append(_gap([k], _name(new, p["n"]), _name(new, p["n"]), 1, [e["label"], ep["nums"][top]["label"]], [e["ck"], ep["nums"][top]["ck"]], {"card": ep["nums"][top]["label"]}, {"card": e["label"]},
                               "%s: card %s came after %s, so the reel counter went backwards. The counter may have been reset, or the card was renamed." % (who, _name(new, p["n"]), _name(ep, top)), explained))
            cur[p["pre"]] = new
            epochs.append(new)
        else:
            ep["nums"][p["n"]] = e                                         # a new number inside or above the span: a hole is judged below, so a late card heals its own gap
    out = list(events)
    for ep in epochs:
        nums = sorted(ep["nums"])
        for a, b in zip(nums, nums[1:]):
            for rg in _ranges(list(range(a + 1, b))):
                keys = [_key("title", "gap", norm, ep["pre"], ep["first_ck"], n) for n in rg]
                first, last = _name(ep, rg[0]), _name(ep, rg[-1])
                ea, eb = ep["nums"][a], ep["nums"][b]
                if len(rg) == 1:
                    text = "%s: card %s is missing between %s and %s. A card may not have been offloaded." % (who, first, _name(ep, a), _name(ep, b))
                else:
                    text = "%s: cards %s to %s (%d cards) are missing between %s and %s. Cards may not have been offloaded." % (who, first, last, len(rg), _name(ep, a), _name(ep, b))
                out.append(_gap(keys, first, last, len(rg), [ea["label"], eb["label"]], [ea["ck"], eb["ck"]], {"card": ea["label"]}, {"card": eb["label"]}, text, explained))
    return out


def require_reason(note):
    """A sequence warning only goes away with a typed reason (server rule; the page enforces the same)."""
    if len(str(note or "").strip()) < 3:
        raise ValueError("reason required")
    return str(note).strip()


def is_title_key(k):
    return isinstance(k, str) and k.startswith('["title"')
