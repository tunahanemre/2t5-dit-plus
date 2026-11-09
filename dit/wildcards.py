"""Destination path wildcards: the folder a card is copied to is built from a template such as  {project}/{day}_{date}/{camera}_{operator}/{bin}.

  - Tokens are {name}. Every value is made path-safe (no slash, no dots-only, no control characters), so a token can never climb out of the destination.
  - Job-level tokens (project, day, date, camera, operator, roll, bin, volume, submission date / time ...) always have a value.
  - Clip-level tokens (scene, shot, take, reel, codec, label, rating ...) are filled only when EVERY clip of the card carries the same value; one folder
    per card is the rule of this program (a card's files stay together), so a card with two scenes cannot be split by {scene}.
  - A token without a value never stops an offload over a folder name: it prints "no-<token>" and the job note says so.
  - The card's own folder structure is always kept below the resolved path ({folder_structure} is accepted and means exactly that: it adds nothing).
The default template is empty = the original layout (nothing changes until a template is saved in the setting dest_template).
A template that matches a folder that already holds files never reuses it: the engine adds -2, -3 (chain.unique_rel_dir)."""
from __future__ import annotations
import re, time
from . import slate

TOKEN = re.compile(r"\{([a-z_]+)\}")
JOB_TOKENS = {"project": "Project name", "day": "Shooting day (D01)", "date": "Shooting date", "camera": "Camera", "operator": "Operator", "roll": "Roll", "card": "Card label",
              "bin": "Bin name (card label, else volume)", "volume": "Volume name", "source_folder": "Source folder name", "submission_date": "Date of the offload", "submission_time": "Time of the offload",
              "folder_structure": "The card's own folders (always kept)"}
CLIP_TOKENS = {"scene": "Scene", "shot": "Shot", "take": "Take", "episode": "Episode", "reel": "Reel", "codec": "Codec name", "label": "Label", "rating": "Rating", "flag": "Flagged", "caption": "Caption"}
DEFAULT = "{project}/D{day_n}_{date}/{camera}_{operator}/{roll}"            # documentation of the legacy layout; not used as a template ({day_n} is not a token)
EXAMPLE_CAPTION_MAX = 40


RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}
# The pieces of the folder structure builder (dit/foldertree.py). They are filled by the caller in ctx (already shaped), never computed here.
TREE_TOKENS = {"day_dir": "Day folder (D01-10-15OCT)", "roll_dir": "Roll folder (D01-RV-BMD6K-R01)", "day_nn": "Day number (01)", "month_nn": "Month number (10)",
               "dom": "Day of month (15)", "mon": "Month name (OCT)", "kind": "Kind (RV, RA or RP)", "cam_slug": "Camera name for folders (BMD6K)", "roll_no": "Roll number (01)",
               "clip_type": "Clip type (VIDEO, AUDIO, STILLS or MIXED)"}


def reserved(name):
    return str(name).split(".")[0].strip().upper() in RESERVED


def safe(v, maxlen=60, strict=False):
    s = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", "-", str(v)).strip(" .-")
    s = re.sub(r"\s+", " ", s)[:maxlen].strip(" .-")
    if strict:                                    # folder structure builder: NFC, no format / bidi characters, 255 UTF-8 bytes, no Windows reserved name
        import unicodedata
        s = "".join(ch for ch in unicodedata.normalize("NFC", s) if unicodedata.category(ch) != "Cf")
        while len(s.encode("utf-8")) > 255:
            s = s[:-1]
        s = s.strip(" .-")
        if s and reserved(s):
            s += "-"
    return s


def validate(template):
    """-> list of problems (empty = fine)."""
    bad = []
    if not template or not template.strip():
        return ["the template is empty"]
    if template.startswith("/") or ".." in template.split("/") or "\\" in template:
        bad.append("a template is a relative path without '..'")
    for t in TOKEN.findall(template):
        if t not in JOB_TOKENS and t not in CLIP_TOKENS:
            bad.append("unknown token {%s}" % t)
    if re.sub(TOKEN, "", template).replace("/", "").strip() == "" and not TOKEN.search(template):
        bad.append("the template has nothing in it")
    return bad


def _clip_value(token, m):
    t = m.get("technical") or {}
    if token in ("scene", "shot", "take", "episode"):
        return slate.get(m, token, None) or t.get(token) or ""
    if token == "reel": return t.get("reel") or ""
    if token == "codec": return t.get("codec") or ""
    if token == "label": return slate.get(m, "label") or ""
    if token == "rating": return str(slate.get(m, "rating", 0) or 0) if slate.get(m, "rating", None) not in (None, "") else ""
    if token == "flag": return "flagged" if slate.get(m, "flag", False) else ""
    if token == "caption": return safe(slate.get(m, "caption"), EXAMPLE_CAPTION_MAX)
    return ""


def availability(token, clip_metas):
    """For a clip token: how many clips carry a value (the 'n of m clips have this value' line), and the single shared value or None."""
    vals = [_clip_value(token, m) for m in clip_metas]
    have = [v for v in vals if v not in ("", None)]
    uniq = set(have)
    return {"have": len(have), "of": len(vals), "value": next(iter(uniq)) if len(uniq) == 1 and len(have) == len(vals) else None, "varies": len(uniq) > 1}


def resolve(template, ctx, clip_metas=()):
    """-> (path, missing). ctx: project, day (int), date, camera, operator, roll, card, volume, source_folder, now (epoch, optional)."""
    now = time.localtime(ctx.get("now")) if ctx.get("now") else time.localtime()
    missing = []
    vals = {"project": ctx.get("project"), "day": "D%02d" % ctx["day"] if ctx.get("day") is not None else "", "date": ctx.get("date"), "camera": ctx.get("camera"), "operator": ctx.get("operator"),
            "roll": ctx.get("roll"), "card": ctx.get("card"), "bin": ctx.get("card") or ctx.get("volume"), "volume": ctx.get("volume"), "source_folder": ctx.get("source_folder") or ctx.get("volume"),
            "submission_date": time.strftime("%Y-%m-%d", now), "submission_time": time.strftime("%H%M", now), "folder_structure": ""}
    strict = bool(ctx.get("strict"))
    for _t in TREE_TOKENS:                                     # folder structure builder pieces, filled by dit/foldertree.py
        vals[_t] = ctx.get(_t)
    def sub(mm):
        t = mm.group(1)
        if t == "folder_structure":
            return ""
        if t in CLIP_TOKENS:
            a = availability(t, clip_metas)
            v = a["value"]
            why = "varies between clips" if a["varies"] else ("no clip carries it" if not a["have"] else "%d of %d clips carry it" % (a["have"], a["of"]))
        else:
            v = vals.get(t)
            why = "no value"
        v = safe(v, strict=strict) if v not in (None, "") else ""
        if not v:
            missing.append("{%s}: %s" % (t, why))
            return "no-" + t
        return v
    out = TOKEN.sub(sub, template)
    parts = [p for p in out.split("/") if p and p not in (".", "..")]
    return "/".join(parts), missing


def describe(ctx, clip_metas):
    """Token list for the wizard: label, example value and 'n of m clips have this value' for clip-level ones."""
    rows = []
    for t, lab in JOB_TOKENS.items():
        p, miss = resolve("{%s}" % t, ctx)
        rows.append({"token": t, "label": lab, "group": "job", "example": "" if miss and t != "folder_structure" else p, "have": None, "of": None})
    for t, lab in CLIP_TOKENS.items():
        a = availability(t, clip_metas)
        rows.append({"token": t, "label": lab, "group": "clip", "example": a["value"] or "", "have": a["have"], "of": a["of"], "varies": a["varies"]})
    return rows
