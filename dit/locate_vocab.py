"""The object finder's vocabulary and settings profile (spec 4.3, 4.7): 49 labels in 7 prompts (groups A-G, at most 8 labels per prompt), the label presets, the user's own
phrases packed into extra prompts, the alias table and the normalized `opts` that are frozen into every run.  Pure functions, no I/O."""
from __future__ import annotations
import re

VOCAB_VERSION = "v1"
MAX_PER_PROMPT = 8
GROUPS = {
    "A": ["person", "face", "hand", "dog", "cat", "horse", "bird"],
    # B is its OWN short prompt (wave-0 T5: the slate recall was 99 % with this prompt, 82 % when set-gear labels sat in the same prompt).  "slate" is NOT a label or an alias (it fires on gray cards
    # and gray pages); "gray card" is OFF in R1 (recall 57 %, below the 60 % gate); the set-gear labels (boom, stand, camera, tripod) are unproven and live in group H, in no preset (R1.2, QC flags).
    "B": ["clapperboard", "clap board", "color chart"],
    "C": ["car", "motorcycle", "bicycle", "truck", "bus", "steering wheel", "road", "street"],
    "D": ["phone", "laptop", "screen", "gun", "knife", "cigarette"],
    "E": ["glass", "bottle", "cup", "food", "book", "bag"],
    "F": ["table", "chair", "bed", "door", "window", "mirror", "stairs", "building"],
    "G": ["tree", "sky", "water", "sea", "mountain", "fire", "smoke"],
}
GROUPS["H"] = ["boom microphone", "light stand", "camera", "tripod"]            # unproven, in no preset: only a Custom profile can tick it
# How a label is SHOWN (wave-0 T5): a slate is "found"; a color chart is "possible" until a larger test exists; anything in OFF_LABELS is never asked or shown in R1.
DISPLAY_GATE = {"clapperboard": "found", "color chart": "possible"}
OFF_LABELS = ("gray card", "slate")
GROUP_NAMES = {"H": "set gear (unproven)", "A": "people and animals", "B": "slate and chart", "C": "vehicles and roads", "D": "devices and hazards", "E": "everyday things", "F": "rooms and structures", "G": "nature and sky"}
PRESETS = {"full": list("ABCDEFG"), "standard": list("ABC"), "basic": list("A")}
LABEL_MODES = ("full", "standard", "basic", "custom")
SLATE_GROUP = "B"                         # S1 always asks it on the head frames
ALL_LABELS = [l for g in GROUPS.values() for l in g]
ALIAS = {"people": "person", "man": "person", "woman": "person", "motorbike": "motorcycle", "bike": "bicycle", "cellphone": "phone", "mobile phone": "phone", "smartphone": "phone",
         "monitor": "screen", "television": "screen", "tv": "screen", "pistol": "gun", "firearm": "gun", "cigarette butt": "cigarette", "wine glass": "glass", "drinking glass": "glass",
         "mug": "cup", "doorway": "door", "stair": "stairs", "staircase": "stairs", "ocean": "sea", "mountains": "mountain", "trees": "tree", "handbag": "bag", "backpack": "bag",
         "wheel": "steering wheel",
         "clap board": "clapperboard", "clapper board": "clapperboard", "clapper": "clapperboard", "colour chart": "color chart",
         "boom mic": "boom microphone", "boom pole": "boom microphone"}
DEFAULT_OPTS = {"labels": "full", "groups": [], "phrases": [], "every_s": 1.0, "dedupe": True}
EVERY_MIN, EVERY_MAX = 0.5, 600.0
MAX_PHRASES = 64
MAX_PHRASE_LEN = 60


class OptsError(ValueError):
    """A settings value that is refused; the message names the field and says what to do."""


def norm_label(label):
    """A model answer -> the canonical label (known vocabulary), or the cleaned phrase itself; None when empty."""
    s = re.sub(r"\s+", " ", (label or "").strip().lower().replace("-", " ").strip(" .,:;"))
    if not s:
        return None
    if s in ALIAS:
        return ALIAS[s]
    if s in ALL_LABELS:
        return s
    if s.endswith("s") and s[:-1] in ALL_LABELS:
        return s[:-1]
    return s


def clean_phrase(p):
    s = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f<>\[\]{}|,]", " ", str(p or "")).strip().lower())
    if not s:
        return None
    if len(s) > MAX_PHRASE_LEN:
        raise OptsError("phrases: \"%s...\" is longer than %d characters; shorten it" % (s[:20], MAX_PHRASE_LEN))
    return s


def normalize(o=None, base=None):
    """Settings -> the normalized dict that is frozen into locate_run.opts and compared for equality.  Raises OptsError (field named, fix stated)."""
    cur = {**DEFAULT_OPTS, **(base or {})}
    o = dict(o or {})
    cur.update({k: v for k, v in o.items() if k in DEFAULT_OPTS and v is not None})
    mode = str(cur["labels"]).lower()
    if mode not in LABEL_MODES:
        raise OptsError("labels: choose one of %s" % ", ".join(LABEL_MODES))
    groups = cur["groups"]
    if isinstance(groups, str):
        groups = [g for g in re.split(r"[,\s]+", groups.upper()) if g]
    groups = sorted({str(g).upper() for g in (groups or [])})
    bad = [g for g in groups if g not in GROUPS]
    if bad:
        raise OptsError("groups: %s is not one of A-G (or H, set gear)" % ", ".join(bad))
    phrases = []
    for p in (cur["phrases"] or []):
        c = clean_phrase(p)
        if c and c not in phrases:
            phrases.append(c)
    if len(phrases) > MAX_PHRASES:
        raise OptsError("phrases: at most %d own phrases; remove some" % MAX_PHRASES)
    if mode == "custom":
        if not groups and not phrases:
            raise OptsError("labels: Custom needs at least one ticked group or one phrase; tick a group or pick Full")
    else:
        groups, phrases = [], []                                 # only Custom carries them
    try:
        every = float(cur["every_s"])
    except (TypeError, ValueError):
        raise OptsError("every_s: a number of seconds between %g and %g" % (EVERY_MIN, EVERY_MAX))
    if every != every or not EVERY_MIN <= every <= EVERY_MAX:
        raise OptsError("every_s: between %g and %g seconds" % (EVERY_MIN, EVERY_MAX))
    d = cur["dedupe"]
    if isinstance(d, str):
        d = d.strip().lower() in ("1", "true", "on", "yes")
    return {"labels": mode, "groups": groups, "phrases": phrases, "every_s": round(every, 3), "dedupe": bool(d)}


def profile(opts):
    """-> [(group id, [labels])] in a fixed order: the prompts one frame is asked.  Custom: ticked groups, then the own phrases packed 8 per extra prompt X1, X2 ..."""
    o = normalize(opts)
    if o["labels"] != "custom":
        ids = PRESETS[o["labels"]]
        return [(g, list(GROUPS[g])) for g in ids]
    out = [(g, list(GROUPS[g])) for g in o["groups"]]
    ph = o["phrases"]
    for i in range(0, len(ph), MAX_PER_PROMPT):
        out.append(("X%d" % (i // MAX_PER_PROMPT + 1), ph[i:i + MAX_PER_PROMPT]))
    return out


def group_ids(opts):
    return [g for g, _ in profile(opts)]


def head_groups(opts):
    """What a head frame is asked: the profile plus group B (S1 always asks it)."""
    ids = group_ids(opts)
    return ids if SLATE_GROUP in ids else [SLATE_GROUP] + ids


def labels_of(grp, opts=None):
    if grp in GROUPS:
        return list(GROUPS[grp])
    for g, l in profile(opts or {"labels": "custom", "phrases": []}):
        if g == grp:
            return l
    return []


def prompt_of(labels):
    """The model prompt: labels joined with </c> (hyphens as spaces)."""
    return "</c>".join(str(l).replace("-", " ") for l in labels)


def prompt_for(grp, opts):
    for g, l in profile(opts):
        if g == grp:
            return prompt_of(l)
    if grp == SLATE_GROUP:
        return prompt_of(GROUPS["B"])
    raise KeyError(grp)
