"""Project folder structure builder (spec 2026-11-09 dit-folder-structure-builder, v2).

A project owns a TREE of folders. Fixed folders (no per-card piece in the name) are created on every backup drive (copy A and B) before the first byte; the day folder and the roll
folder of a card are created with the card. The Drive copy gets the landing path only. Nothing here moves, renames, empties or deletes a folder, and nothing is ever created on a camera card.

  tree JSON  {"v":1,"nodes":[{"id","name","role","lazy","children":[...]}]}      the implicit root is the project folder `{project}`
  roles      footage (RV) | sound (RA) | stills (RP): the leaf a card lands in (its own folders go below it)
  stored     project_tree: one immutable row per saved revision (append-only, replicated like track_name); folder_tpl: user templates (same shape)

Pure functions first, then the DB side, then the only writers: ensure_tree and claim_landing (strict, O_NOFOLLOW, one level at a time)."""
from __future__ import annotations
import os, re, json, hashlib, time, unicodedata, logging
from . import wildcards, guard, config, db

log = logging.getLogger("dit.foldertree")

MAX_DEPTH, MAX_NODES, MAX_BYTES = 12, 300, 40000
MAX_NAME, MAX_PATH, WARN_PATH, WORST_PATH, MAX_ABS = 64, 180, 140, 240, 1000
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")      # fixed English table, never strftime (locale independent)
ROLES = ("footage", "sound", "stills")
KIND_OF_ROLE = {"footage": "RV", "sound": "RA", "stills": "RP"}
ROLE_OF_KIND = {v: k for k, v in KIND_OF_ROLE.items()}
INTERNAL_NAMES = {"_REPORTS", "_HANDOVER", "_REPORT", "_QUARANTINE", "_player", "_UNRESOLVED", "_METADATA", "_DIT-OFFLOADS"}       # DIT+ own folders: never a user folder at the top
ILLEGAL = re.compile(r"[/\\:*?\"<>|\x00-\x1f]")
PER_CARD = {"roll_dir", "roll_no", "roll", "card", "volume", "bin", "submission_time", "source_folder"}       # a piece that differs between two cards
CAMERA_PIECES = {"cam_slug", "roll_dir", "camera"}
STATIC_PIECES = {"project"}
CARD_MARKERS = ("DCIM", "PRIVATE", "CONTENTS", "XDROOT", "BPAV")
ALL_PIECES = set(wildcards.JOB_TOKENS) | set(wildcards.CLIP_TOKENS) | set(wildcards.TREE_TOKENS)
SAMPLE = {"project": "2026-11-ACME-COMMERCIAL", "day": 3, "date": "2026-11-09", "camera": "CamA", "operator": "Ayse", "roll": "R001", "card": "B02", "volume": "NO NAME",
          "source_folder": "NO NAME", "day_n": 3, "day_date": "2026-11-09", "cam_slug": "BMD6K", "roll_no": 1, "kind": "RV", "clip_type": "VIDEO"}


class TreeError(ValueError):
    """A folder could not be prepared; the text is what the page shows."""


class Conflict(ValueError):
    """The structure was changed elsewhere (409)."""


# ======================================================================================================================
# names
# ======================================================================================================================
_TR_FOLD = str.maketrans({"ç": "c", "Ç": "C", "ğ": "g", "Ğ": "G", "ı": "i", "İ": "I", "ö": "o", "Ö": "O", "ş": "s", "Ş": "S", "ü": "u", "Ü": "U"})


def slug_of(label):
    """The camera name for folders: NFC, upper case, A-Z and 0-9 only ('BMD 6K' -> BMD6K). Never contains a dash, so a roll name stays parseable."""
    s = str(label or "").translate(_TR_FOLD)                       # Turkish letters first (before upper-casing: i/İ differ), then any other accent
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).upper()
    return re.sub(r"[^A-Z0-9]+", "", s) or "CAM"


def day_dir(n, date):
    y, m, d = (int(x) for x in str(date).split("-")[:3])
    return "D%02d-%02d-%02d%s" % (n, m, d, MONTHS[m - 1])


def roll_dir(n, kind, cam_slug, roll_no):
    return "D%02d-%s-%s-R%02d" % (n, kind, cam_slug, roll_no)


def make_ctx(proj_name, day_n, day_date, cam_slug, kind, roll_no, *, camera="", operator="", roll="", card="", volume="", clip_type="VIDEO"):
    """The values of every piece for one card. `strict` switches the value pipeline to the builder's (NFC, no Cf characters, 255 bytes, reserved-name guard)."""
    y, m, d = (int(x) for x in str(day_date).split("-")[:3])
    return {"strict": True, "project": proj_name, "day": day_n, "date": day_date, "camera": camera, "operator": operator, "roll": roll, "card": card, "volume": volume,
            "source_folder": volume, "day_dir": day_dir(day_n, day_date), "roll_dir": roll_dir(day_n, kind, cam_slug, roll_no), "day_nn": "%02d" % day_n, "month_nn": "%02d" % m,
            "dom": "%02d" % d, "mon": MONTHS[m - 1], "kind": kind, "cam_slug": cam_slug, "roll_no": "%02d" % roll_no, "clip_type": clip_type}


def check_segment(seg):
    """The last line of defence on a RESOLVED folder name (after substitution): non-empty, not . or .., no separator, no control, format or bidi character."""
    if not seg or seg in (".", "..") or ILLEGAL.search(seg) or any(unicodedata.category(c) in ("Cf", "Cc") for c in seg):
        raise TreeError("a folder name came out as %r, which cannot be a folder" % seg)
    if len(seg.encode("utf-8")) > 255:
        raise TreeError("a folder name is longer than 255 bytes")
    return seg


def pieces_of(name):
    return wildcards.TOKEN.findall(name or "")


def is_dynamic(node):
    return any(t not in STATIC_PIECES for t in pieces_of(node.get("name")))


def is_lazy(node):
    return bool(node.get("lazy")) or is_dynamic(node)


# ======================================================================================================================
# the built-in templates (code, not rows: versioned with the app)
# ======================================================================================================================
def _n(path, name, children=None, role=None, lazy=False):
    return {"id": "b" + hashlib.sha1((path + "/" + name).encode()).hexdigest()[:8], "name": name, "role": role, "lazy": lazy, "children": children or []}


def _leafs(parent, names):
    return [_n(parent, x) for x in names]


def builtin_2t5():
    """The real project structure (2026-10-MERZIGO-NEXTBIGTHING): 17 folders with the project folder; day and roll folders go straight into the media folders (no 00-RAWs)."""
    def media(parent, name, role):
        p = parent + "/" + name
        return _n(parent, name, [_n(p, "{day_dir}", [_n(p + "/{day_dir}", "{roll_dir}", role=role, lazy=True)], lazy=True)])
    a = "00-ASSETs"
    return {"v": 1, "nodes": [
        _n("", a, [media(a, "00-VIDEOs", "footage"), media(a, "01-PHOTOs", "stills"), media(a, "02-AUDIOs", "sound"), _n(a, "03-GRAPHICs")]),
        _n("", "01-DOCs", [_n("01-DOCs", "00-D-PROJECTs", _leafs("01-DOCs/00-D-PROJECTs", ["00-BRIEF", "01-BREAKDOWN", "02-LOCATION"]))]),
        _n("", "02-IMPORTs", _leafs("02-IMPORTs", ["00-VIDEOs", "01-STILLs", "02-AUDIOs", "03-GRAPHICs"])),
        _n("", "03-EXPORTs")]}


def _full_fragment():
    ai = "00-ASSETs/04-AI"
    refs = ["00-FACEs", "01-BODYs", "02-WARDROBEs", "03-LOCATIONs", "04-STYLEs", "05-MOTIONs", "06-VOICEs"]
    def sub(parent, name, kids=()):
        p = parent + "/" + name
        return _n(parent, name, [k if isinstance(k, dict) else _n(p, k) for k in kids])
    def base(parent, name, kids):
        p = parent + "/" + name
        return _n(parent, name, [_n(p, k) for k in kids])
    img, vid = ai + "/01-IMG", ai + "/02-VID"
    ai_node = sub("00-ASSETs", "04-AI", [
        sub(ai, "00-REFs", refs),
        sub(ai, "01-IMG", [base(img, "00-I-BASE", ["00-T2I", "01-I2I", "02-FSWAP", "03-IPADAPT", "04-CNET"]), "01-I-SEL", "02-I-POST"]),
        sub(ai, "02-VID", [base(vid, "00-V-BASE", ["00-I2V", "01-T2V", "02-V2V", "03-A2V", "04-R2V"]), "01-V-SEL", "02-V-POST"]),
        sub(ai, "03-AUD", ["00-VOICE", "01-MUSIC", "02-SFX", "03-STEMs"]),
        sub(ai, "04-COMP", ["00-MASKs", "01-LAYERs", "02-FINALs"]),
        sub(ai, "05-READY", ["00-RDY-IMGs", "01-RDY-VIDs", "02-RDY-AUDs"])])
    ex = "03-EXPORTs"
    exports = [sub(ex, "00-E-TO-AI", ["00-FRAMEs", "01-SEQs", "02-CLIPs", "03-PHOTOs", "04-MASKs", "05-CTRLs", "06-AUDIOs"]), _n(ex, "01-E-AUDIOs"), _n(ex, "02-E-PHOTOs"), _n(ex, "03-E-VIDEOs")]
    return {"00-ASSETs": [ai_node], "03-EXPORTs": exports}


def merge_into(tree, additions):
    """Add the nodes of `additions` ({parent name: [nodes]}) below the matching top-level folders; a name that is already there (ignoring case) is kept as it is. -> a new tree."""
    t = json.loads(json.dumps(tree))
    def has(kids, nm):
        return next((k for k in kids if k["name"].casefold() == nm.casefold()), None)
    def add(kids, nodes):
        for nd in nodes:
            hit = has(kids, nd["name"])
            if hit is None:
                kids.append(json.loads(json.dumps(nd)))
            else:
                add(hit.setdefault("children", []), nd.get("children") or [])
    for parent, nodes in additions.items():
        p = has(t["nodes"], parent)
        if p is None:
            p = _n("", parent)
            t["nodes"].append(p)
        add(p.setdefault("children", []), nodes)
    return t


def with_full(tree):
    """Create full tree: the 04-AI tree and the export sub-folders, added by an explicit action only (never part of the default)."""
    return merge_into(tree, _full_fragment())


def full_count(tree):
    return len(fixed_paths(with_full(tree), "P")) - len(fixed_paths(tree, "P"))


# ======================================================================================================================
# walking
# ======================================================================================================================
def walk(tree):
    """-> (node, [ancestors incl. node], depth) for every node, depth first, in order."""
    def rec(nodes, up, d):
        for n in nodes:
            chain = up + [n]
            yield n, chain, d
            yield from rec(n.get("children") or [], chain, d + 1)
    yield from rec(tree.get("nodes") or [], [], 1)


def count_nodes(tree):
    return sum(1 for _ in walk(tree))


def fixed_paths(tree, project):
    """Every fixed folder, in order, as a path from the project folder down (the project folder itself first). Lazy and dynamic folders (and what is below them) are not in it."""
    out = [project]
    def rec(nodes, base):
        for n in nodes:
            if is_lazy(n):
                continue
            name = wildcards.resolve(n["name"], {"project": project, "strict": True})[0] or n["name"]
            p = base + "/" + name
            out.append(p)
            rec(n.get("children") or [], p)
    rec(tree.get("nodes") or [], project)
    return out


def role_node(tree, role):
    for n, chain, _d in walk(tree):
        if n.get("role") == role:
            return n, chain
    return None, None


# ======================================================================================================================
# validation (runs on save, preview AND every use)
# ======================================================================================================================
def _name_problems(name, top):
    """-> list of messages for one folder name (text with {pieces})."""
    bad = []
    if not isinstance(name, str) or not name.strip():
        return ["Give the folder a name."]
    if ILLEGAL.search(re.sub(r"\{[a-z_]+\}", "", name)) or any(unicodedata.category(c) in ("Cf", "Cc") for c in name):
        bad.append("A folder name cannot contain / \\ : * ? \" < > |.")
    if name in (".", "..") or name != name.strip(" ") or name.startswith(".") or name.endswith("."):
        bad.append("A folder name cannot start or end with a dot or a space.")
    lit = re.sub(r"\{[a-z_]+\}", "", name)
    opens, closes = name.count("{"), name.count("}")
    toks = pieces_of(name)
    if opens != closes or opens != len(toks):
        bad.append("A piece in this name is not closed. Pieces look like {camera}.")
    for t in toks:
        if t not in ALL_PIECES:
            bad.append("Unknown piece {%s}. Pick one from the list." % t)
    if toks and set(toks) == {"folder_structure"}:
        bad.append("Unknown piece {folder_structure}. Pick one from the list.")
    if not toks:
        if wildcards.reserved(name) or name == ".DS_Store" or name.startswith("._"):
            bad.append("%s is a reserved name on some drives. Use another." % name)
        if top and name in INTERNAL_NAMES:
            bad.append("%s is used by DIT+. Use another." % name)
    if len(lit) > MAX_NAME or len(lit.encode("utf-8")) > 255:
        bad.append("Too long: 64 characters at most.")
    return list(dict.fromkeys(bad))


def sample_ctx(project=None, **kw):
    s = dict(SAMPLE)
    s.update(kw)
    if project:
        s["project"] = project
    return make_ctx(s["project"], s["day_n"], s["day_date"], s["cam_slug"], s["kind"], s["roll_no"], camera=s["camera"], operator=s["operator"], roll=s["roll"], card=s["card"],
                    volume=s["volume"], clip_type=s["clip_type"])


def validate(tree, project=None, ctx=None):
    """-> {"problems": [{"node","msg"}], "warnings": [...], "notes": [...], "fixed": [paths], "count": N, "landing": {role: sample path}}.
    A hostile or damaged tree (wrong version, too big, wrong types) yields problems and nothing else; it is never resolved."""
    out = {"problems": [], "warnings": [], "notes": [], "fixed": [], "count": 0, "landing": {}}
    P, W, N = out["problems"], out["warnings"], out["notes"]

    def bad(node, msg):
        P.append({"node": node, "msg": msg})
    try:
        raw = json.dumps(tree, sort_keys=True)
    except (TypeError, ValueError):
        bad(None, "This structure cannot be read.")
        return out
    if len(raw.encode()) > MAX_BYTES:
        bad(None, "This structure is too big.")
        return out
    if not isinstance(tree, dict) or tree.get("v") != 1 or not isinstance(tree.get("nodes"), list):
        bad(None, "This structure cannot be read.")
        return out
    seen_ids, shapes_ok = set(), True
    def shape(nodes, d):
        nonlocal shapes_ok
        if d > MAX_DEPTH:
            bad(None, "Too deep: 12 levels at most.")
            shapes_ok = False
            return
        for n in nodes:
            if not isinstance(n, dict) or not isinstance(n.get("name"), str) or not isinstance(n.get("id"), str) or not isinstance(n.get("children", []), list) \
                    or n.get("role") not in (None,) + ROLES or n["id"] in seen_ids or len(n["id"]) > 40:
                bad(n.get("id") if isinstance(n, dict) else None, "This structure cannot be read.")
                shapes_ok = False
                return
            seen_ids.add(n["id"])
            if "children" not in n:
                n["children"] = []
            shape(n["children"], d + 1)
            if not shapes_ok:
                return
    shape(tree["nodes"], 1)
    if not shapes_ok:
        return out
    total = count_nodes(tree)
    out["count"] = total
    if total > MAX_NODES:
        bad(None, "Too many folders: %d at most." % MAX_NODES)
        return out
    roles = {}
    for n, chain, depth in walk(tree):
        for m in _name_problems(n["name"], depth == 1):
            bad(n["id"], m)
        sib = (chain[-2]["children"] if len(chain) > 1 else tree["nodes"])
        if sum(1 for s in sib if unicodedata.normalize("NFC", s["name"]).casefold() == unicodedata.normalize("NFC", n["name"]).casefold()) > 1:
            bad(n["id"], "Two folders here are called %s. Names are not case sensitive on the drives." % n["name"])
        if n.get("role"):
            roles.setdefault(n["role"], []).append(n)
        if n.get("role"):
            if n.get("children"):
                bad(n["id"], "This folder holds the cards' own folders, so it cannot have subfolders.")
            if not (set(pieces_of(n["name"])) & PER_CARD):
                bad(n["id"], "This folder's name must change per card. Add the Roll folder piece.")
        if is_lazy(n):
            for c in n.get("children") or []:
                if not is_lazy(c):
                    bad(c["id"], "A folder inside a per-card folder must change per card too, or be marked as created with the first card.")
        if is_dynamic(n) and not any(a.get("role") for a in _descendants_and_self(n)):
            bad(n["id"], "Nothing is copied into this folder, so its pieces would stay empty.")
        if n.get("role") and is_dynamic(n) is False and set(pieces_of(n["name"])) & PER_CARD:
            pass
    if "footage" not in roles:
        bad(None, "Mark one folder for camera footage.")
    for r, lst in roles.items():
        if len(lst) > 1:
            for n in lst[1:]:
                bad(n["id"], "Only one folder can hold %s." % {"footage": "camera footage", "sound": "sound", "stills": "photos"}[r])
    if not P:
        for n, chain, depth in walk(tree):
            sibs = chain[-2]["children"] if len(chain) > 1 else tree["nodes"]
            if is_dynamic(n) and any(not is_dynamic(s) for s in sibs if s is not n):
                W.append({"node": n["id"], "msg": "Fixed and per-card folders sit side by side here."})
                break
        proj = project or SAMPLE["project"]
        ctx = ctx or sample_ctx(proj)
        for r in ROLES:
            nd, chain = role_node(tree, r)
            if nd is None:
                if r != "footage":
                    N.append("No %s folder: %s cards go into the Footage folder." % ({"sound": "Sound", "stills": "Photos"}[r], {"sound": "recorder", "stills": "photo"}[r]))
                continue
            try:
                kind = KIND_OF_ROLE[r]
                c2 = dict(ctx, kind=kind, roll_dir=roll_dir(int(ctx.get("day") or 1), kind, ctx.get("cam_slug") or "CAM", int(ctx.get("roll_no") or 1)))
                rel, _miss = landing_from_chain(chain, c2, proj)
            except TreeError as e:
                bad(nd["id"], str(e))
                continue
            out["landing"][r] = rel
            if len(rel) > MAX_PATH:
                bad(nd["id"], "The path is %d characters; %d is the limit. Shorten a name." % (len(rel), MAX_PATH))
            elif len(rel) > WARN_PATH:
                W.append({"node": nd["id"], "msg": "The path is %d characters. Keep it under %d." % (len(rel), WARN_PATH)})
            names = " ".join(c["name"] for c in chain)
            pcs = set(pieces_of(names))
            if r == "footage" and not (pcs & CAMERA_PIECES):
                W.append({"node": nd["id"], "msg": "No camera in the path. Cards from different cameras would mix."})
            if not (pcs & PER_CARD):
                W.append({"node": nd["id"], "msg": "Two cards would share this folder. The second one becomes <name>-2."})
            worst = len(proj) + sum((60 * max(1, len(pieces_of(c["name"]))) if pieces_of(c["name"]) else len(c["name"])) + 1 for c in chain)
            if worst > WORST_PATH:
                W.append({"node": nd["id"], "msg": "With the longest names this path could pass %d characters." % WORST_PATH})
    out["fixed"] = fixed_paths(tree, project or SAMPLE["project"]) if not P else []
    return out


def _descendants_and_self(n):
    yield n
    for c in n.get("children") or []:
        yield from _descendants_and_self(c)


def landing_from_chain(chain, ctx, project):
    """Resolve the chain of node names into the relative path `<project>/a/b/c`. Single pass through wildcards.resolve; every resolved segment is re-checked."""
    segs, missing = [], []
    first = wildcards.resolve("{project}", {"project": project, "strict": True})[0]
    segs.append(check_segment(first))
    for nd in chain:
        s, miss = wildcards.resolve(nd["name"], ctx)
        missing += miss
        segs.append(check_segment(s))
    rel = "/".join(segs)
    if len(rel) > MAX_ABS:
        raise TreeError("The path is %d characters, which is too long for a drive." % len(rel))
    return rel, missing


def landing(tree, role, ctx, project):
    """The path a card of this role lands in. A role with no folder falls back to the footage folder. -> (rel, missing)."""
    nd, chain = role_node(tree, role)
    if nd is None:
        nd, chain = role_node(tree, "footage")
    if nd is None:
        raise TreeError("This structure has no folder for camera footage.")
    return landing_from_chain(chain, ctx, project)


def check_tree(tree, project):
    """Used on every use. Raises TreeError with the first problem."""
    v = validate(tree, project)
    if v["problems"]:
        raise TreeError(v["problems"][0]["msg"])
    return v


# ======================================================================================================================
# legacy layout -> tree
# ======================================================================================================================
LEGACY_CHAIN = ["{day}_{date}", "{camera}_{operator}", "{roll}"]


def from_legacy(tpl):
    """The tree that gives exactly today's paths. Mirrors Hub.layout(): an empty or invalid template, or one that resolves to nothing, falls back to the original layout.
    -> {"tree", "lossless": bool, "note"}."""
    segs = None
    note = None
    if tpl and not wildcards.validate(tpl):
        segs = [s for s in tpl.split("/") if s and s not in (".", "..")]
        if segs and segs[0] == "{project}":
            segs = segs[1:]
        elif segs:
            note = "The original layout did not start with the project name. The project folder is added in front."
        segs = [s for s in segs if s != "{folder_structure}"]
    if not segs:
        segs, tpl = list(LEGACY_CHAIN), ""
    kids = None
    for i, s in reversed(list(enumerate(segs))):
        kids = [{"id": "l%d" % i, "name": s, "role": "footage" if i == len(segs) - 1 else None, "lazy": True, "children": kids or []}]
    return {"tree": {"v": 1, "nodes": kids}, "lossless": note is None, "note": note}


def legacy_tpl(project_id):
    """The legacy template of a project: the snapshot taken at upgrade (per Mac), else the machine setting. '' = the original layout."""
    snaps = db.get_setting("legacy_tpl_by_project", {}) or {}
    if str(project_id) in snaps:
        return snaps[str(project_id)] or ""
    return db.get_setting("dest_template", None) or ""


def snapshot_legacy():
    """Once, on upgrade: every project that has no folder structure keeps the layout it started with, frozen per Mac. NULL (never snapshotted) is kept apart from ''."""
    snaps = dict(db.get_setting("legacy_tpl_by_project", {}) or {})
    cur = db.get_setting("dest_template", None) or ""
    changed = False
    for p in db.q("SELECT id FROM project"):
        if str(p["id"]) not in snaps and not db.one("SELECT 1 FROM project_tree WHERE project_id=? LIMIT 1", (p["id"],)):
            snaps[str(p["id"])] = cur
            changed = True
    if changed:
        db.set_setting("legacy_tpl_by_project", snaps)


# ======================================================================================================================
# the stored structure (project_tree: immutable revisions) and templates (folder_tpl)
# ======================================================================================================================
def _rows(project_id):
    return db.q("SELECT * FROM project_tree WHERE project_id=? ORDER BY rev, id", (project_id,))


def current(project_id):
    """The structure in force: {"id","rev","tree","legacy","apply_from_day","roll_reset_daily","started_from","conflict":[rows of the other heads]} or None (never had one = legacy layout).
    A revision is a head when no other revision names it as its base or among its merges; two heads mean two Macs saved from the same base: both are returned, none is lost."""
    rows = _rows(project_id)
    if not rows:
        return None
    refd = set()
    for r in rows:
        if r["base_id"] is not None:
            refd.add(r["base_id"])
        try:
            refd |= set(json.loads(r["merges"] or "[]"))
        except ValueError:
            pass
    heads = [r for r in rows if r["id"] not in refd] or [rows[-1]]
    heads.sort(key=lambda r: (r["rev"], r["id"]))
    top = heads[-1]
    try:
        tree = json.loads(top["json"] or "{}")
    except ValueError:
        tree = {}
    return {"id": top["id"], "rev": top["rev"], "tree": tree, "legacy": bool(top["legacy"]), "apply_from_day": top["apply_from_day"], "roll_reset_daily": bool(top["roll_reset_daily"]),
            "started_from": top["started_from"], "conflict": [h for h in heads[:-1]]}


def tree_for_day(project_id, day_n):
    """The tree a job of this shoot day uses, or None (legacy layout)."""
    c = current(project_id)
    if not c or c["legacy"]:
        return None
    if c["apply_from_day"] and day_n is not None and day_n < c["apply_from_day"]:
        return None
    return c


def tree_at_rev(project_id, rev):
    for r in _rows(project_id):
        if r["rev"] == rev:
            try:
                return json.loads(r["json"])
            except ValueError:
                return None
    return None


def save(project_id, tree, expect_rev, who="", apply_from_day=None, roll_reset_daily=None, started_from=None, legacy=False, project_name=None):
    """Store a new revision. Validates first (422 for the caller); a stale expect_rev is a Conflict. -> {"rev","id","diff"}."""
    proj = db.one("SELECT name FROM project WHERE id=?", (project_id,))
    if not proj:
        raise ValueError("unknown project")
    cur = current(project_id)
    cur_rev = cur["rev"] if cur else 0
    if expect_rev == "any":
        pass                                                  # internal callers (a new project, Use original layout) that read the revision themselves
    elif (expect_rev is None and cur) or (expect_rev is not None and int(expect_rev) != cur_rev):
        raise Conflict("The structure was changed elsewhere.")
    if not legacy:
        v = validate(tree, proj["name"])
        if v["problems"]:
            raise TreeError(v["problems"][0]["msg"])
    old = cur["tree"] if cur and not cur["legacy"] else None
    d = diff(old, tree, project_id, proj["name"]) if old and not legacy else {"added": [], "renamed": [], "moved": [], "removed": [], "merges": [], "populated": {}}
    merges = [h["id"] for h in (cur["conflict"] if cur else [])]
    rid = db.run("INSERT INTO project_tree(project_id,rev,base_id,json,roll_reset_daily,apply_from_day,started_from,legacy,merges,who,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (project_id, cur_rev + 1, cur["id"] if cur else None, json.dumps(tree if not legacy else {}, sort_keys=True),
                  int(cur["roll_reset_daily"] if (cur and roll_reset_daily is None) else bool(roll_reset_daily)),
                  apply_from_day if apply_from_day is not None else (cur["apply_from_day"] if cur and not legacy else None),
                  started_from if started_from is not None else (cur["started_from"] if cur else None), int(bool(legacy)), json.dumps(merges), who or "", db.now()))
    from . import audit
    audit.log("folder_tree_saved", project=proj["name"], rev=cur_rev + 1, legacy=bool(legacy), added=len(d["added"]), renamed=len(d["renamed"]), moved=len(d["moved"]), removed=len(d["removed"]))
    return {"rev": cur_rev + 1, "id": rid, "diff": d}


def use_original_layout(project_id, who=""):
    return save(project_id, {}, "any", who, legacy=True)


def seed_new_project(project_id):
    """A new project starts from the template named in `default_folder_template` ('2T5' by default; 'legacy' = the original layout)."""
    name = db.get_setting("default_folder_template", "2T5") or "2T5"
    if name == "legacy":
        return None
    t = template_tree(name)
    if t is None:
        t, name = builtin_2t5(), "2T5"
    return save(project_id, t, None, "new project", started_from=name)


def template_tree(name):
    if name == "2T5":
        return builtin_2t5()
    for t in templates():
        if t["name"] == name or t["id"] == name:
            return t["tree"]
    return None


def templates():
    """Built-in 2T5 first, then the users' templates (newest revision per key; deleted ones left out)."""
    out = [{"id": "2T5", "name": "2T5", "builtin": True, "tree": builtin_2t5()}]
    latest = {}
    for r in db.q("SELECT * FROM folder_tpl ORDER BY created, id"):
        latest[r["tkey"]] = r
    for r in latest.values():
        if r["deleted"]:
            continue
        try:
            out.append({"id": r["tkey"], "name": r["name"], "builtin": False, "tree": json.loads(r["json"])})
        except ValueError:
            continue
    return out


def save_template(name, tree, tkey=None):
    name = (name or "").strip()
    if not 1 <= len(name) <= 40:
        raise ValueError("Give the template a name of 1 to 40 characters.")
    if name.casefold() == "2t5":
        raise ValueError("2T5 is built in. Use another name.")
    v = validate(tree)
    if v["problems"]:
        raise TreeError(v["problems"][0]["msg"])
    if any(t["name"].casefold() == name.casefold() and t["id"] != tkey for t in templates()):
        raise ValueError("A template with that name exists. Pick another name.")
    tkey = tkey or hashlib.sha1(("%s%s%s" % (name, time.time(), os.urandom(4).hex())).encode()).hexdigest()[:12]
    db.run("INSERT INTO folder_tpl(tkey,name,json,deleted,created) VALUES(?,?,?,0,?)", (tkey, name, json.dumps(tree, sort_keys=True), db.now()))
    return tkey


def delete_template(tkey):
    if tkey == "2T5":
        raise ValueError("The 2T5 template is read-only.")
    cur = next((t for t in templates() if t["id"] == tkey), None)
    if not cur:
        raise KeyError("no such template")
    db.run("INSERT INTO folder_tpl(tkey,name,json,deleted,created) VALUES(?,?,?,1,?)", (tkey, cur["name"], json.dumps(cur["tree"], sort_keys=True), db.now()))


def row_ok(table, row):
    """A replicated row is applied only if its tree passes the checks (a hostile or damaged one is refused on arrival)."""
    try:
        if table == "folder_tpl" and row.get("deleted"):
            return True
        if table == "project_tree" and row.get("legacy"):
            return True
        tree = json.loads(row.get("json") or "")
    except (ValueError, TypeError):
        return False
    return not validate(tree)["problems"]


def diff(old, new, project_id=None, project=None):
    """What a save changes, by node id: added, renamed, moved, removed, and merges (a new fixed path equal ignoring case to an existing one) plus how many offloads sit in a changed folder."""
    def idx(t):
        out = {}
        for n, chain, _d in walk(t or {"nodes": []}):
            out[n["id"]] = (n["name"], [c["id"] for c in chain[:-1]], "/".join(c["name"] for c in chain))
        return out
    a, b = idx(old), idx(new)
    d = {"added": [b[i][2] for i in b if i not in a], "removed": [a[i][2] for i in a if i not in b], "renamed": [], "moved": [], "merges": [], "populated": {}}
    for i in b:
        if i in a:
            if a[i][0] != b[i][0]:
                d["renamed"].append({"from": a[i][2], "to": b[i][2]})
            elif a[i][1] != b[i][1]:
                d["moved"].append({"from": a[i][2], "to": b[i][2]})
    old_fixed = {p.casefold() for p in fixed_paths(old or {"nodes": []}, "P")} if old else set()
    for n, chain, _d in walk(new):
        if n["id"] not in a and not is_lazy(n) and ("P/" + "/".join(c["name"] for c in chain)).casefold() in old_fixed:
            d["merges"].append("/".join(c["name"] for c in chain))           # a new fixed folder with the name of one that exists (ignoring case): new offloads go into it
    if project_id is not None and project:
        for r in d["renamed"] + d["moved"] + [{"from": x} for x in d["removed"]]:
            pre = project + "/" + r["from"]
            n = db.one("SELECT COUNT(DISTINCT d.job_id) n FROM job_dest d JOIN job j ON j.id=d.job_id WHERE j.project_id=? AND (d.rel_dir LIKE ? OR d.rel_dir LIKE ?)",
                       (project_id, pre.replace("%", "") + "/%", "%/" + pre.replace("%", "") + "/%"))["n"]
            if n:
                d["populated"][r["from"]] = n
    return d


# ======================================================================================================================
# per card: kind, camera slug, roll number, the pinned layout
# ======================================================================================================================
VIDEO_EXT = {".mp4", ".mov", ".mxf", ".avi", ".mts", ".m2ts", ".braw", ".r3d", ".ari", ".arx", ".crm", ".mkv", ".mpg"}
AUDIO_EXT = {".wav", ".bwf", ".mp3", ".aac", ".aif", ".aiff", ".flac", ".m4a", ".w64"}
STILL_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".dng", ".cr2", ".cr3", ".arw", ".nef", ".raf", ".orf", ".rw2", ".heic", ".exr", ".dpx"}


def kind_of_source(path, cap_files=4000, cap_secs=3.0):
    """RV | RA | RP and the clip type from the card's OWN files (extensions), never from folder names. Video wins; video plus others is MIXED but still RV;
    sound only is RA; photos only is RP; nothing readable is RV. The walk is capped in files and seconds."""
    counts = {"v": 0, "a": 0, "s": 0}
    t0, n = time.time(), 0
    try:
        for r, ds, fs in os.walk(path):
            ds[:] = [d for d in ds if d not in config.SKIP_NAMES and not d.startswith(".")]
            for f in fs:
                if f.startswith("."):
                    continue
                n += 1
                e = os.path.splitext(f)[1].lower()
                if e in VIDEO_EXT:
                    counts["v"] += 1
                elif e in AUDIO_EXT:
                    counts["a"] += 1
                elif e in STILL_EXT:
                    counts["s"] += 1
                if n >= cap_files or time.time() - t0 > cap_secs:
                    raise StopIteration
    except StopIteration:
        pass
    except OSError:
        pass
    kinds = [k for k, c in counts.items() if c]
    if counts["v"]:
        return "RV", "MIXED" if len(kinds) > 1 else "VIDEO"
    if counts["a"]:
        return "RA", "MIXED" if len(kinds) > 1 else "AUDIO"
    if counts["s"]:
        return "RP", "STILLS"
    return "RV", "VIDEO"


def camera_slug_taken(project_id, slug, except_id=None):
    return db.one("SELECT id FROM camera WHERE project_id=? AND slug=? AND id IS NOT ?", (project_id, slug, except_id)) is not None


def default_camera_slug(project_id, label, except_id=None):
    base = slug_of(label)
    s, i = base, 1
    while camera_slug_taken(project_id, s, except_id):
        i += 1
        s = "%s%d" % (base, i)
    return s


def ensure_camera_slug(cam, stamped=True):
    """The camera's slug, created once from its name. Existing cameras are backfilled with a number when two names give the same slug."""
    if cam.get("slug"):
        return cam["slug"]
    s = default_camera_slug(cam["project_id"], cam["label"], cam["id"])
    if stamped:
        db.run("UPDATE camera SET slug=? WHERE id=?", (s, cam["id"]))          # a slug chosen while pinning a card is a real change: it replicates
    else:
        _write_slug_unstamped(cam["id"], s)
    return s


def _write_slug_unstamped(cam_id, slug):
    """A backfilled slug is derived data, not an edit: written under dual.applying() so the row keeps its updated_at / wslot and queues no node_chg (it can never win last-writer-wins over the other Mac's newer edit)."""
    from . import dual
    with dual.applying():
        db.run("UPDATE camera SET slug=? WHERE id=?", (slug, cam_id))


def backfill_slugs():
    """Cameras that existed before the builder get their folder name once (a number is added when two names give the same one)."""
    for cam in db.q("SELECT * FROM camera WHERE slug IS NULL OR slug=''"):
        ensure_camera_slug(cam, stamped=False)


def next_roll_no(project_id, cam_slug, day_n, reset_daily):
    """The next roll number of this camera, from the rolls already pinned on any job (both Macs' jobs replicate): continuous across the project, or restarting each day."""
    if reset_daily:
        r = db.one("SELECT COALESCE(MAX(roll_no),0) m FROM job WHERE project_id=? AND cam_slug=? AND day_n=?", (project_id, cam_slug, day_n))
    else:
        r = db.one("SELECT COALESCE(MAX(roll_no),0) m FROM job WHERE project_id=? AND cam_slug=?", (project_id, cam_slug))
    return int(r["m"]) + 1


def roll_clashes(project_id):
    """Two jobs of one camera with the same roll number (two Macs offloading the same camera at once): the rows to alert about."""
    cur = current(project_id)
    reset = bool(cur and cur["roll_reset_daily"])
    seen, out = {}, []
    for r in db.q("SELECT id, cam_slug, roll_no, day_n FROM job WHERE project_id=? AND roll_no IS NOT NULL AND cam_slug IS NOT NULL AND state!='cancelled' ORDER BY id", (project_id,)):
        k = (r["cam_slug"], r["roll_no"], r["day_n"] if reset else 0)
        seen.setdefault(k, []).append(r["id"])
    for k, ids in seen.items():
        if len(ids) > 1:
            out.append({"cam_slug": k[0], "roll_no": k[1], "jobs": ids})
    return out


def pin(job, proj, day, cam, card, volume_name):
    """Pin the layout of a resolved job in tree mode (once). Writes job.layout_json, day_n, day_date, roll_no, cam_slug, kind, tree_rev. -> the layout dict, or None for the legacy layout."""
    if job.get("layout_json"):
        try:
            return json.loads(job["layout_json"])
        except ValueError:
            pass
    cur = tree_for_day(job["project_id"], day["n"])
    if cur is None:
        return None
    slug = ensure_camera_slug(cam)
    if job.get("kind") in ROLE_OF_KIND:                                      # read from the card's files when the job was made
        kind = job["kind"]
        try:
            clip_type = json.loads(job.get("card_json") or "{}").get("clip_type") or {"RV": "VIDEO", "RA": "AUDIO", "RP": "STILLS"}[kind]
        except ValueError:
            clip_type = {"RV": "VIDEO", "RA": "AUDIO", "RP": "STILLS"}[kind]
    else:
        kind, clip_type = kind_of_source(job["source_path"]) if job.get("source_path") and os.path.isdir(job["source_path"]) else ("RV", "VIDEO")
    from .chain import slug as legacy_slug
    with db._wlock:
        roll_no = next_roll_no(job["project_id"], slug, day["n"], cur["roll_reset_daily"])
        ctx = make_ctx(proj["name"], day["n"], day["date"], slug, kind, roll_no, camera=legacy_slug(cam["label"]), operator=legacy_slug(job.get("operator") or "NoOperator"),
                       roll=job.get("roll") or "ROLL", card=(card or {}).get("card_label") or job.get("card_label") or "", volume=volume_name or job.get("source_name") or "", clip_type=clip_type)
        check_tree(cur["tree"], proj["name"])
        rel, missing = landing(cur["tree"], ROLE_OF_KIND[kind], ctx, proj["name"])
        lay = {"rel": rel, "rev": cur["rev"], "day_n": day["n"], "day_date": day["date"], "roll_no": roll_no, "cam_slug": slug, "kind": kind, "clip_type": clip_type, "missing": missing}
        db.run("UPDATE job SET layout_json=?, day_n=?, day_date=?, roll_no=?, cam_slug=?, kind=?, tree_rev=? WHERE id=?",
               (json.dumps(lay), day["n"], day["date"], roll_no, slug, kind, cur["rev"], job["id"]))
    return lay


# ======================================================================================================================
# where it may be written, and the only two writers
# ======================================================================================================================
def destination_refusal(root, role, source_path=None):
    """Why this root must never receive a structure or a card copy (a text), or None. Not a mount proof (guard.prove does that): an ALLOWED location. A (and B): never the Drive-copy
    volume, never anything under a Google Drive mirror or an unmounted hub mount, never a camera card (layout markers), never the card being copied or its device."""
    try:
        rp = os.path.realpath(root)
    except OSError:
        return "that is not an allowed backup location"
    low = rp
    if "/CloudStorage/GoogleDrive" in low or "/Library/CloudStorage/" in low:
        return "that is not an allowed backup location"
    home_mnt = os.path.join(os.path.expanduser("~"), "mnt", "hub-")
    if rp.startswith(home_mnt) and not guard.is_mount_root(rp):
        return "that is not an allowed backup location"
    name = os.path.basename(rp.rstrip("/"))
    if role != "D" and guard.is_drive_copy(name):
        return "that is not an allowed backup location"
    if role == "D" and not guard.is_drive_copy(name):
        return "that is not an allowed backup location"
    try:
        tops = set(os.listdir(rp))
    except OSError:
        tops = set()
    if tops & set(CARD_MARKERS):
        return "that looks like a camera card, not a backup drive"
    if source_path:
        try:
            sp = os.path.realpath(source_path)
            if rp == sp or rp.startswith(sp.rstrip("/") + "/") or sp.startswith(rp.rstrip("/") + "/"):
                return "that is the card being copied"
            if os.path.isdir(sp) and guard.dev(sp) == guard.dev(rp):
                return "that is the card being copied"
        except OSError:
            pass
    return None


def ensure_tree(root, prefix, tree, project):
    """Create every FIXED folder of the structure under root/prefix/project, empty, idempotent. Existing folders are never renamed, moved or emptied; links and files in the way are refused.
    -> (created: [relative paths], total: number of fixed folders). Raises TreeError(text)."""
    check_tree(tree, project)
    names = [x for x in (prefix or "").strip("/").split("/") if x]
    created = []
    try:
        fd = os.open(root, guard._DIRFLAGS)
    except OSError as e:
        raise TreeError("%s is not a folder this program may use (%s)" % (root, e.strerror))
    total = 0
    try:
        base_dev = os.fstat(fd).st_dev
        pfd = guard.strict_walk(fd, names + [check_segment(wildcards.resolve("{project}", {"project": project, "strict": True})[0])], base_dev, [], created)
        try:
            def rec(dfd, nodes, shown):
                nonlocal total
                for n in nodes:
                    if is_lazy(n):
                        continue
                    nm = check_segment(wildcards.resolve(n["name"], {"project": project, "strict": True})[0])
                    cfd = guard.strict_walk(dfd, [nm], base_dev, shown, created)
                    total += 1
                    try:
                        rec(cfd, n.get("children") or [], shown + [nm])
                    finally:
                        os.close(cfd)
            rec(pfd, tree["nodes"], names + [project])
        finally:
            if pfd != fd:
                os.close(pfd)
    except guard.GuardError as e:
        raise TreeError(str(e))
    finally:
        os.close(fd)
    return created, total + 1


def claim_landing(root, prefix, rel):
    """Make the card's own roll folder: parents as needed, the last name claimed with mkdir (an existing folder of that name is NEVER adopted: the next free -2, -3 is taken).
    -> (rel with prefix, suffix number or 1)."""
    parts = [x for x in ((prefix or "").strip("/") + "/" + rel).split("/") if x]
    leaf, parents = parts[-1], parts[:-1]
    try:
        fd = os.open(root, guard._DIRFLAGS)
    except OSError as e:
        raise TreeError("%s is not a folder this program may use (%s)" % (root, e.strerror))
    try:
        base_dev = os.fstat(fd).st_dev
        pfd = guard.strict_walk(fd, parents, base_dev, [])
        try:
            n = 1
            while True:
                name = leaf if n == 1 else "%s-%d" % (leaf, n)
                try:
                    os.mkdir(name, 0o777, dir_fd=pfd)
                    return "/".join(parents + [name]), n
                except FileExistsError:
                    n += 1
                    if n > 99:
                        raise TreeError("%s already has 99 folders called %s" % (os.path.basename(root), leaf))
                except OSError as e:
                    raise TreeError(guard.friendly_oserror(e, "/".join(parents + [name])))
        finally:
            if pfd != fd:
                os.close(pfd)
    except guard.GuardError as e:
        raise TreeError(str(e))
    finally:
        os.close(fd)
