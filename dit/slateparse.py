"""Slate parser: OCR words with boxes (from tools/dit-slate-ocr.swift) -> slate fields. Pure functions, no I/O.

A slate frame is a frame whose text holds slate LABELS (EN: SCENE/SC, SHOT, TAKE/TK, ROLL, CAM(ERA), PROD(UCTION), DIRECTOR, DOP, DATE, TC;
TR: SAHNE, PLAN, CEKIM/CEK, KAMERA, YONETMEN, TARIH, PROJE). Turkish letters are folded (C, S, G, I, O, U) before matching, and a label may carry one
wrong letter (handwriting, blur). The VALUE of a label is found by position, never by regex on the whole text:
  1. glued to the label in the same word   (SC12, SCENE:12A)
  2. the next word to the RIGHT on the same row, with no other label between
  3. the word BELOW it (the usual classic-board cell: small label, written value under it)
Every label/value pair is then matched across the whole board at once, cheapest pair first, each word used once, and the value must fit the field
(a scene looks like 12A, a take is a number, a date looks like a date). A frame is only called a slate with at least two label families and a valid
scene/shot/take value (or two valid values, or one value next to a timecode). Nothing is guessed: no valid value, no field.
"""
from __future__ import annotations
import re

CORE = ("scene", "shot", "take")
FIELDS = ("scene", "shot", "take", "roll", "camera", "date", "prod", "director", "dop", "tc")
TEXT_FIELDS = ("prod", "director", "dop")
LABELS = {
    # EN, TR, and the common others (FR PLAN/PRISE, DE SZENE/EINSTELLUNG, ES ESC/TOMA, IT SCENA, RU as written on real boards)
    "scene": ("SCENE", "SC", "SCN", "SAHNE", "SZENE", "ESC", "ESCENA", "SEC", "SCENA", "СЦЕНА"),
    "shot": ("SHOT", "PLAN", "SLATE", "SETUP", "SET-UP", "EINSTELLUNG", "КАДР"),      # UK: the SLATE number is the shot (see SLATE_WORDS)
    "take": ("TAKE", "TK", "CEKIM", "CEK", "PRISE", "TOMA", "ДУБЛЬ", "ДУБЛ"),
    "roll": ("ROLL", "ROL"),
    "camera": ("CAMERA", "CAM", "KAMERA", "KAM"),
    "prod": ("PROD", "PRODUCTION", "PROJECT", "PROJE"),
    "director": ("DIRECTOR", "DIR", "YONETMEN", "REGIE"),
    "dop": ("DOP", "DP", "CAMERAMAN"),
    "date": ("DATE", "TARIH", "DATUM"),
    "tc": ("TC", "TIMECODE"),
}
SLATE_WORDS = ("SLATE",)         # maps to shot ONLY when the board has no SHOT / PLAN / SET-UP label of its own: then it is only a number that must not be taken for scene / take
LABEL_TO_FIELD = {w: f for f, ws in LABELS.items() for w in ws}
# labels a board carries that this reader does not keep (slate number, fps, disc, studio ...): they only claim their own value so it is not taken for scene/shot/take
OTHER_LABELS = ("FPS", "DISC", "SHOW", "STUDIO", "SOUND", "SND", "MOS", "LENS", "FILTER", "FILTRE", "SYNC", "FRAME", "KADR", "DUBL", "DUBLE", "EPISODE", "EP")
LABEL_TO_FIELD.update({w: "_other" for w in OTHER_LABELS})
FOLD = str.maketrans({"İ": "I", "ı": "I", "Ç": "C", "ç": "C", "Ş": "S", "ş": "S", "Ğ": "G", "ğ": "G", "Ö": "O", "ö": "O", "Ü": "U", "ü": "U"})
STRIP = ".:#-=,;()[]{}|_*'\"`"
CONFUSE = {"O": "0", "I": "1", "L": "1", "|": "1", "S": "5", "B": "8", "Z": "2", "G": "6"}
DATEISH_RE = re.compile(r"^\d{1,4}[./\-]\d{1,2}([./\-]\d{0,4})?\.?$")                    # a date as handwriting breaks it up: 25.03 or 25.03.16 (it is claimed by DATE, never taken for a scene)
TC_RE = re.compile(r"^\d{2}[:;.]\d{2}[:;.]\d{2}[:;.]\d{2}$")
DATE_RE = re.compile(r"^\d{1,4}[./\-]\d{1,2}[./\-]\d{1,4}$")
CODE_RE = {
    "scene": re.compile(r"^(\d{1,4}[A-Z]{0,2}|[A-Z]{1,2}\d{1,4}[A-Z]?|\d{1,3}[-./]\d{1,3}[A-Z]?)$"),
    "shot": re.compile(r"^(\d{1,4}[A-Z]{0,2}|[A-Z]|[A-Z]{1,2}\d{1,4}[A-Z]?|\d{1,3}[-./]\d{1,3}[A-Z]?)$"),
    "take": re.compile(r"^(\d{1,3}|[A-Z])$"),               # some crews letter their takes (73 / 365 / A)
    "roll": re.compile(r"^([A-Z]{0,2}\d{1,4}[A-Z]?|[A-Z]{1,3})$"),
    "camera": re.compile(r"^[A-Z0-9]{1,3}$"),
}
HOW = {"glued": 1.0, "right": 0.95, "below": 0.9}


def norm(t):
    return (t or "").translate(FOLD).upper().strip()


def _clean(t):
    return norm(t).strip(STRIP)


def _ed1(a, b):
    """True when a and b differ by at most one substituted, inserted or deleted letter."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


def label_of(word):
    """-> (field, rest) when `word` is a label (rest = a value glued to it, '' when none), else None."""
    n = _clean(word)
    if not n:
        return None
    if n in LABEL_TO_FIELD:
        return LABEL_TO_FIELD[n], ""
    raw = norm(word)
    for lab in sorted(LABEL_TO_FIELD, key=len, reverse=True):         # SC12, SCENE:12A, SCENE12A
        if raw.startswith(lab) and len(raw) > len(lab):
            tail = raw[len(lab):]
            rest = tail.lstrip(":.#=-").strip(STRIP)
            if rest and (tail[0] in ":.#=-" or tail[0].isdigit()):
                return LABEL_TO_FIELD[lab], rest
    if len(n) >= 5:                                                   # one wrong letter in a long label (SCENF, DIRECTOP, KAMERE)
        for lab, f in LABEL_TO_FIELD.items():
            if len(lab) >= 5 and _ed1(n, lab):
                return f, ""
    return None


def fix_digits(field, tok):
    """-> (value or None, repaired?). Take is a number (or one letter): O/l/S read for 0/1/5 are repaired. Scene/shot keep a trailing letter.
    A token that ends on a slash or dash is half a value (73/74 with the 74 lost): not read at all."""
    raw = (tok or "").strip()
    t = raw.strip(STRIP).upper()
    if not t or raw.endswith(("/", "-")):
        return None, False
    if field == "take":
        if re.fullmatch(r"\d{1,3}", t):
            return t, False
        if re.fullmatch(r"[0-9OIL|SBZG]{1,3}", t):                       # O / I / l / S / B / Z / G in a number are misread digits (a lone B is an 8, not a letter take)
            v = "".join(CONFUSE.get(ch, ch) for ch in t)
            return (v, True) if v.isdigit() else (None, False)
        return (t, False) if re.fullmatch(r"[A-Z]", t) else (None, False)
    if field in ("scene", "shot") and re.fullmatch(r"[0-9OI]+", t) and any(ch.isdigit() for ch in t) and re.search(r"[OI]", t):
        v = t.replace("O", "0").replace("I", "1")                          # scene letters skip I and O (they read as 1 and 0): 1O is 10
        return (v, True) if CODE_RE[field].match(v) else (None, False)
    if field in CODE_RE and CODE_RE[field].match(t) and not (t.isalpha() and len(t) > 1):
        return t, False
    if field in ("scene", "shot"):
        m = re.match(r"^([0-9OIL|SBZG]+)([A-Z]{0,2})$", t)
        if m and any(ch.isdigit() for ch in m.group(1)):
            v = "".join(CONFUSE.get(ch, ch) for ch in m.group(1)) + m.group(2)
            if CODE_RE[field].match(v):
                return v, True
    return None, False


def _items(obs):
    out = []
    for o in obs:
        w = {"t": o["t"], "c": float(o.get("c", 1)), "x": o["x"], "y": o["y"], "w": o["w"], "h": o["h"], "l": o.get("l", 0)}
        w["cx"], w["cy"], w["r"], w["b"] = w["x"] + w["w"] / 2, w["y"] + w["h"] / 2, w["x"] + w["w"], w["y"] + w["h"]
        out.append(w)
    return _join_fractions(out)


def _join_fractions(items):
    """Handwriting: '120/ 1' or '73 / 74' come back as separate words. A word that ends on a slash / dash (or a lone slash) and the word right after it on the line are one value."""
    by = {}
    for w in items:
        by.setdefault(w["l"], []).append(w)
    out = []
    for lid, ws in by.items():
        ws.sort(key=lambda z: z["x"])
        cur = None
        for w in ws:
            if cur is not None and (cur["t"].rstrip().endswith(("/", "-")) or w["t"].lstrip().startswith("/")) and w["x"] - cur["r"] < 1.2 * max(cur["h"], w["h"]) \
                    and (cur["t"].strip("/-") or w["t"].strip("/-")) and not label_of(cur["t"]) and not label_of(w["t"]):
                t = cur["t"].rstrip() + w["t"].lstrip()
                x, y, r, b = min(cur["x"], w["x"]), min(cur["y"], w["y"]), max(cur["r"], w["r"]), max(cur["b"], w["b"])
                cur = dict(cur, t=t, x=x, y=y, w=r - x, h=b - y, r=r, b=b, cx=(x + r) / 2, cy=(y + b) / 2, c=min(cur["c"], w["c"]))
                continue
            if cur is not None:
                out.append(cur)
            cur = w
        if cur is not None:
            out.append(cur)
    return out


def parse_frame(obs, aspect=1.78):
    """OCR words of ONE frame in the upright orientation -> {labels, fields, families, tc, score, is_slate, text}. fields: {name: {v, conf, how}}."""
    items = _items(obs)
    labels, plain = [], []
    prev = {}
    for it in sorted(items, key=lambda z: (z["l"], z["x"])):
        lb = label_of(it["t"])
        p = prev.get(it["l"])
        prev[it["l"]] = it
        if lb and lb[0] in TEXT_FIELDS and p is not None and not label_of(p["t"]) and sum(ch.isalpha() for ch in p["t"]) >= 2 and not any(ch.isdigit() for ch in p["t"]):
            lb = None                                                    # MOST PRODUCTION: a word of the written name, not the PRODUCTION label
        if lb:
            f, rest = lb
            it["f"], it["rest"] = f, rest
            labels.append(it)
        else:
            plain.append(it)
    _slate_alt(labels)
    _columns(labels)
    tc = next((_clean(i["t"]) for i in items if TC_RE.match(_clean(i["t"]))), None)
    fam = {l["f"] for l in labels} - {"_other"}
    fields, used = {}, set()
    # 1. glued values (SC12)
    pend = []
    for lb in labels:
        if lb["rest"] and lb["f"] != "_other":
            v = _value(lb["f"], lb["rest"])
            if v and lb["f"] not in fields:
                fields[lb["f"]] = {"v": v[0], "conf": round(min(lb["c"], 1.0) * HOW["glued"] * (0.9 if v[1] else 1.0), 2), "how": "glued"}
                continue
        if lb["f"] == "_other" or lb["f"] not in fields:
            pend.append(lb)
    # 2. position: cheapest label/value pair first, one value per label, each word used once
    lines = {}
    for p in plain:
        lines.setdefault(p["l"], []).append(p)
    phrases = []
    for lid, ws in lines.items():
        ws.sort(key=lambda z: z["x"])
        t = " ".join(z["t"] for z in ws)
        ph = {"t": t, "c": min(z["c"] for z in ws), "x": ws[0]["x"], "y": min(z["y"] for z in ws), "r": ws[-1]["r"], "b": max(z["b"] for z in ws),
              "h": max(z["h"] for z in ws), "l": lid, "ws": ws}
        ph["w"], ph["cx"], ph["cy"] = ph["r"] - ph["x"], (ph["x"] + ph["r"]) / 2, (ph["y"] + ph["b"]) / 2
        phrases.append(ph)
    pairs = []
    for lb in pend:
        cands = phrases if lb["f"] in TEXT_FIELDS else plain
        for it in cands:
            v = _text_value(it["t"]) if lb["f"] in TEXT_FIELDS else _value(lb["f"], it["t"])
            if not v:
                continue
            hit = _geom(lb, it, labels)
            if hit:
                how, cost = hit
                pairs.append((cost, id(lb), id(it), lb, it, v, how))
    pairs.sort(key=lambda z: z[:3])
    taken = set()
    for cost, _, _, lb, it, v, how in pairs:
        if (lb["f"] != "_other" and lb["f"] in fields) or id(lb) in taken or id(it) in taken:
            continue
        taken.update((id(lb), id(it)))
        if "ws" in it:
            taken.update(id(z) for z in it["ws"])
        if lb["f"] == "_other":                                           # the board's slate number, fps ... : it only keeps its own value away from scene / shot / take
            continue
        fields[lb["f"]] = {"v": v[0], "conf": round(min(lb["c"], it["c"]) * HOW[how] * (0.9 if v[1] else 1.0), 2), "how": how}
    valid_core = [f for f in CORE if f in fields]
    others_valid = [f for f in fields if f not in CORE and f != "tc"]
    core_found = len(fam & set(CORE))
    # at least half of the scene/shot/take labels seen must have a value: a board read the wrong way up has its values on the wrong side of every label
    is_slate = bool(valid_core) and (len(fam) >= 2) and (len(valid_core) + (1 if tc else 0) >= 2 or len(fam) >= 3) and len(valid_core) * 2 >= core_found
    score = sum(fields[f]["conf"] for f in valid_core) + 0.25 * sum(fields[f]["conf"] for f in others_valid) + (0.2 if tc else 0)
    return {"labels": sorted(fam), "fields": fields, "families": len(fam), "tc": tc, "score": round(score, 3), "is_slate": is_slate,
            "try_flip": len(fam) >= 2 and (not is_slate or len(valid_core) < core_found),
            "text": "\n".join(" ".join(z["t"] for z in sorted(ws, key=lambda q: q["x"])) for _, ws in sorted(_by_line(items).items()))}


def is_slate_word(t):
    n = _clean(t)
    return any(n == w or n.startswith(w) for w in SLATE_WORDS)


def _slate_alt(labels):
    """SLATE is the shot number (UK boards) only when the board has no real shot label; otherwise it just claims its own value."""
    true_shot = any(l["f"] == "shot" and not is_slate_word(l["t"]) for l in labels)
    for l in labels:
        if l["f"] == "shot" and is_slate_word(l["t"]):
            l["slate"] = True
            if true_shot:
                l["f"] = "_other"


def _columns(labels):
    """Each label's column: from its own left edge to the next label on its row (else a plain default width). A value must sit in its label's column, not straddle two."""
    for lb in labels:
        nxt = [o["x"] for o in labels if o is not lb and abs(o["cy"] - lb["cy"]) <= 0.8 * max(o["h"], lb["h"]) and o["x"] > lb["r"] - 0.2 * lb["w"]]
        lb["c0"] = lb["x"] - 0.01
        lb["c1"] = min(nxt) if nxt else lb["x"] + max(3.0 * lb["w"], 0.22)


def _in_column(lb, it):
    """A value word belongs to a label's column when its centre is inside it and it does not run far into the next one (a word spanning two label columns is nobody's value)."""
    c0, c1 = lb.get("c0"), lb.get("c1")
    if c0 is None:
        return True
    span = max(c1 - c0, 0.04)
    return c0 - 0.15 * span <= it["cx"] <= c1 + 0.05 * span and it["r"] <= c1 + 0.3 * span and it["x"] >= c0 - 0.35 * span


def _by_line(items):
    d = {}
    for i in items:
        d.setdefault(i["l"], []).append(i)
    return d


def _value(field, tok):
    """-> (value, repaired) when `tok` is a valid value for `field`."""
    t = tok.strip(STRIP)
    if field == "_other":
        return (t, False) if 1 <= len(t) <= 10 else None
    if field == "date":
        return (t, False) if (DATE_RE.match(t) or DATEISH_RE.match(t)) else None
    if field == "tc":
        return (t, False) if TC_RE.match(t) else None
    if field in CODE_RE:
        v, rep = fix_digits(field, t)
        return (v, rep) if v and _plausible(field, v) else None
    return None


def _plausible(field, v):
    """Values a real board can carry, and that a stray number (fps sticker, a date, a name) is unlikely to look like. Found on real boards: a date 19.03 read as the shot, a sticker
    50 as the take, the M of MGM as a lettered take. A take letter is A-E, a take number 1-40, a shot has no decimal point (73/74 style fractions are fine)."""
    if field == "take":
        return (v in "ABCDE") if v.isalpha() else (v.isdigit() and 1 <= int(v) <= 40) or v == "0" * len(v) and len(v) <= 2
    if field == "shot":
        return "." not in v
    if field == "scene":
        return not re.fullmatch(r"\d{2}\.\d{2}(\.\d{2,4})?", v)                    # 19.03 / 25.03.16 is a date, not a scene (7.2 and 73/74 are fine)
    return True


def _text_value(t):
    s = t.strip(STRIP + " ")
    c = _clean(s).replace(" ", "")
    if len(s) < 3 or len(s) > 48 or label_of(s) or sum(ch.isalpha() for ch in s) < 2:
        return None
    if DATE_RE.match(c) or TC_RE.match(c) or any(rx.match(c) for rx in CODE_RE.values()):            # 12A / A003 / 08-11-2026 are other fields' values, not a name
        return None
    return (s, False)


def _geom(lb, it, labels):
    """-> (how, cost) when word `it` can be the value of label `lb`, else None. Lower cost = better."""
    hl = max(lb["h"], 0.004)
    if abs(it["cy"] - lb["cy"]) > 0.7 * max(lb["h"], it["h"]) and "c1" in lb and not _in_column(lb, it):   # under the label but in another column (or straddling two): not its value
        return None
    if abs(it["cy"] - lb["cy"]) <= 0.7 * max(lb["h"], it["h"]) and it["x"] >= lb["x"] + lb["w"] * 0.5:        # same row, to the right
        gap = it["x"] - lb["r"]
        if gap > max(2.5 * lb["w"], 0.04):               # a value is written next to its label; a word far along the row belongs to the next cell
            return None
        for o in labels:                                                                                      # another label between them: not this label's value
            if o is not lb and abs(o["cy"] - lb["cy"]) <= 0.7 * max(lb["h"], o["h"]) and lb["r"] <= o["x"] < it["x"]:
                return None
        return "right", max(gap, 0) / hl * 0.15
    dy = it["cy"] - 0.5 * min(it["h"], 3 * hl) - lb["b"]                                                     # top of the value (a tall handwritten line box is capped) below the label
    if -0.3 * hl <= dy <= 6 * hl and it["cy"] > lb["cy"]:                                                     # under the label
        if abs(it["cx"] - lb["cx"]) > max(0.5 * (lb["w"] + it["w"]) + 0.04, 0.13):                          # the value sits in the label's column, not in the cell beside it
            return None
        for o in labels:                                                                                      # another label between ours and the value, at least as close to the value's column: its value
            if o is not lb and o["y"] >= lb["b"] - 0.2 * hl and o["b"] <= it["y"] + 0.5 * it["h"] and abs(o["cx"] - it["cx"]) <= abs(lb["cx"] - it["cx"]):
                return None
        ox = abs(it["cx"] - lb["cx"])
        return "below", 1.0 + dy / hl * 0.8 + ox * 30
    return None


# ------------------------------------------------------------------------------------------------------ cells (slate reader v2)
def _row_order(ws):
    """Words of a cell in reading order: rows by vertical centre (a row is within 0.6 of the taller word's height), then left to right."""
    out, rows = [], []
    for w in sorted(ws, key=lambda z: z["cy"]):
        for r in rows:
            if abs(w["cy"] - r[0]["cy"]) <= 0.6 * max(w["h"], r[0]["h"]):
                r.append(w)
                break
        else:
            rows.append([w])
    for r in rows:
        out += sorted(r, key=lambda z: z["x"])
    return out


def _cell_value(field, toks, rest=""):
    """Value of ONE cell for `field` from its words (the label already taken out): the glued rest, the whole cell joined (73 / 74 -> 73/74), else one word, biggest first
    (handwriting is large, printed leftovers are small). -> (value, repaired, how) or None."""
    ws = [t for t in toks if _clean(t["t"]) or t["t"].strip() in ("/", "-")]
    if ws:
        hmax = max(t["h"] for t in ws)
        ws = [t for t in ws if t["h"] >= 0.2 * hmax]
    ws = _row_order(ws)
    if field in ("scene", "shot") and ws:
        joined = "".join(t["t"].strip() for t in ws)
        if joined.endswith(("/", "-")) or joined.startswith("/"):                # 73/ with the 74 unread: half a value, never written as 73
            return None
    if field in TEXT_FIELDS:
        s = " ".join(t["t"] for t in ws)
        v = _text_value(s)
        return (v[0], v[1], "cell") if v else None
    cands = []
    if rest:
        cands.append(rest)
    if len(ws) > 1:
        cands.append("".join(t["t"].strip() for t in ws))
        cands.append(" ".join(t["t"].strip() for t in ws))
    for t in sorted(ws, key=lambda z: -(z["w"] * z["h"])):
        cands.append(t["t"])
    for c in cands:
        v = _value(field, c.replace(" ", "") if field != "date" else c.replace(" ", ""))
        if v:
            return v[0], v[1], "cell"
    return None


def parse_cells(cells):
    """OCR of a board's CELLS -> the same shape as parse_frame. `cells`: [{"i", "rect": (x0,y0,x1,y1), "reads": [{"obs": [...words in the crop...], "turn": 0|90|270}]}] in reading order.
    A cell with one label gets its value from the rest of the cell. A cell with a label and nothing else takes the unlabeled cell below it (else the one to its right).
    A cell with several labels (the grid was not found there) is read by position like a whole frame. Rotated reads (turn != 0) only tell which label a vertical-label cell has."""
    infos = []
    for c in cells:
        up = next((r for r in c["reads"] if r["turn"] == 0), None)
        items = _items(up["obs"]) if up else []
        labs, plain = [], []
        for it in sorted(items, key=lambda z: (z["l"], z["x"])):
            lb = label_of(it["t"])
            if lb:
                it["f"], it["rest"] = lb
                labs.append(it)
            else:
                plain.append(it)
        vlabs = []
        for r in c["reads"]:
            if r["turn"] == 0:
                continue
            for it in _items(r["obs"]):
                lb = label_of(it["t"])
                if lb and lb[0] != "_other" and not lb[1]:
                    it["f"], it["rest"] = lb
                    vlabs.append(it)
        infos.append({"c": c, "labs": labs, "plain": plain, "vlabs": vlabs, "obs": up["obs"] if up else []})
    _slate_alt([l for i in infos for l in i["labs"] + i["vlabs"]])
    fields, labels_seen, used = {}, set(), set()

    def put(f, v, conf, how):
        if f not in fields:
            fields[f] = {"v": v[0], "conf": round(conf * (0.9 if v[1] else 1.0), 2), "how": how}

    for k, i in enumerate(infos):
        fams = {l["f"] for l in i["labs"] if l["f"] != "_other"} | {l["f"] for l in i["vlabs"]}
        i["fams"] = fams
        labels_seen |= fams
    for k, i in enumerate(infos):
        fams = i["fams"]
        if len(fams) >= 2 and i["obs"]:                                   # no grid line between two labels: read this cell by position
            p = parse_frame(i["obs"])
            for f, v in p["fields"].items():
                if f not in fields:
                    fields[f] = dict(v, how="cellblob", conf=round(v["conf"] * 0.9, 2))
            used.add(k)
            continue
        if len(fams) != 1:
            continue
        f = next(iter(fams))
        glued = next((l["rest"] for l in i["labs"] if l["f"] == f and l["rest"]), "")
        toks = [t for t in i["plain"]]
        r = _cell_value(f, toks, glued) if f != "tc" else None
        if r:
            put(f, r, 0.92 if not glued else 0.95, "cell")
            used.add(k)
        else:
            i["pending"] = f
    for k, i in enumerate(infos):                                         # a label alone in its cell: the value is in the cell below, else beside it
        f = i.get("pending")
        if not f or f in fields:
            continue
        x0, y0, x1, y1 = i["c"]["rect"]
        best = None
        for j, o in enumerate(infos):
            if j == k or o["fams"] or not o["plain"] or j in used:
                continue
            a, b, c2, d = o["c"]["rect"]
            ov = min(x1, c2) - max(x0, a)
            if a >= x1 - 6 and abs(b - y0) <= 0.35 * (y1 - y0) + 6:       # to the right, in the same band
                cost = 1.0 + (a - x1) / 4000.0
                how = "cell-right"
            elif b >= y1 - 6 and ov >= 0.4 * min(x1 - x0, c2 - a):         # below, over the same columns
                cost = (b - y1) / 4000.0
                how = "cell-below"
            else:
                continue
            if best is None or cost < best[0]:
                best = (cost, j, how)
        if best:
            o = infos[best[1]]
            r = _cell_value(f, o["plain"])
            if r:
                put(f, r, 0.86, best[2])
                used.add(best[1])
    fam = labels_seen - {"_other"}
    tc = None
    for i in infos:
        for t in i["plain"]:
            if TC_RE.match(_clean(t["t"])):
                tc = _clean(t["t"])
                break
    valid_core = [f for f in CORE if f in fields]
    others_valid = [f for f in fields if f not in CORE and f != "tc"]
    core_found = len(fam & set(CORE))
    is_slate = bool(valid_core) and (len(fam) >= 2) and (len(valid_core) + (1 if tc else 0) >= 2 or len(fam) >= 3) and len(valid_core) * 2 >= core_found
    score = sum(fields[f]["conf"] for f in valid_core) + 0.25 * sum(fields[f]["conf"] for f in others_valid) + (0.2 if tc else 0)
    text = "\n".join(" ".join(t["t"] for t in _row_order(i["plain"] + i["labs"])) for i in infos if i["plain"] or i["labs"])
    return {"labels": sorted(fam), "fields": fields, "families": len(fam), "tc": tc, "score": round(score, 3), "is_slate": is_slate, "try_flip": False, "text": text}


def best_of(frames):
    """Pick the best of several parsed frames: [(meta, parsed)] -> (meta, parsed) or None. A frame must be a slate."""
    ok = [(m, p) for m, p in frames if p and p["is_slate"]]
    return max(ok, key=lambda z: (z[1]["score"], -(z[0].get("t") or 0))) if ok else None
