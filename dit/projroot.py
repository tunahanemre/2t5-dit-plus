"""The project folder sits at the drive root (2026-11-11).

  <drive>/<PROJECT>/00-ASSETs/...            media, as the folder template says
  <drive>/<PROJECT>/00-ASSETs/05-PROXIES/    proxies, mirroring the media structure below 00-ASSETs/<media folder>/ (player proxies in _player/)
  <drive>/<PROJECT>/01-DOCs/DIT-REPORTs/     card, clips, day, thumbs sheets, sync reports; DIT-HANDOVER/ holds the day hand-offs (ALE, CSV, lists)
  <drive>/<PROJECT>/<cards>/ascmhl/          ASC MHL stays with the media (the spec puts it in the card folder)

There is no _DIT-OFFLOADS wrapper any more and no drive-level _DIT-PROXIES. This module holds the names, the pure path functions and the one-time MIGRATION of the old layout
(plus its Undo). The migration only RENAMES inside one volume (never a copy, never a file delete): it refuses a target that already exists (that project is skipped and reported),
removes only EMPTY directories (scratch.drop_empty_dirs), repaths the database and finishes with `ascmhl diff` on every moved card folder. Every step is journalled and audit-logged;
undo() replays the journal backwards."""
from __future__ import annotations
import json, os, time, logging
from . import config, db, guard, audit, scratch

log = logging.getLogger("dit.projroot")

OLD_WRAPPER = "_DIT-OFFLOADS"            # the old wrapper folder (migration only)
OLD_PROXIES = "_DIT-PROXIES"             # the old proxy folder (migration only)
OLD_REPORTS, OLD_HANDOVER = "_REPORTS", "_HANDOVER"
DOCS = "01-DOCs"
REPORTS_DIR = DOCS + "/DIT-REPORTs"
HANDOVER_DIR = DOCS + "/DIT-HANDOVER"
PROXY_DIR = "00-ASSETs/05-PROXIES"
SETTING_LAST = "project_root_last_batch"


# ---------------------------------------------------------------------------------------------------------------- pure path functions
def prefix(_name=None):
    """What goes before <PROJECT>/ on a volume: nothing. The project folder is at the volume root on every backup drive (the old per-system-volume wrapper is gone)."""
    return ""


def project_of(rel_dir):
    """The project folder (first component) of a job_dest rel_dir; tolerates the old wrapper prefix."""
    parts = [p for p in (rel_dir or "").split("/") if p]
    if parts and parts[0] == OLD_WRAPPER:
        parts = parts[1:]
    return parts[0] if parts else ""


def mirror(rest):
    """The part of a card folder that a proxy folder mirrors: below the project, and below 00-ASSETs/<media folder> when the card sits there.
    '00-ASSETs/00-VIDEOs/D01-11-11NOV/D01-RV-CAMA-R01' -> 'D01-11-11NOV/D01-RV-CAMA-R01'; '_UNRESOLVED/2026-x/CARD' stays as it is."""
    parts = [p for p in (rest or "").split("/") if p]
    if len(parts) > 2 and parts[0] == "00-ASSETs":
        parts = parts[2:]
    return "/".join(parts)


def old_layout_holds(root, project):
    """True when this project still sits in the OLD place on the drive (<root>/_DIT-OFFLOADS/<project>) and is not at the root yet: nothing new is written for it at the root
    (that would create a second project folder next to the old one and make the later move collide). Reports and proxies of such a project wait for the migration."""
    return bool(project) and _isdir(os.path.join(root, OLD_WRAPPER, project)) and not os.path.lexists(os.path.join(root, project))


def proxy_folder(project):
    """<project>/00-ASSETs/05-PROXIES. Only a copy with no project folder at all (a plain folder opened on its own, no DIT project) keeps the plain `_DIT-PROXIES` folder next to it."""
    return "%s/%s" % (project, PROXY_DIR) if project else OLD_PROXIES


def player_dir(rel_dir):
    """Where the player proxies of a card folder go (relative to the volume): <project>/00-ASSETs/05-PROXIES/_player/<mirrored card folder>."""
    parts = [p for p in (rel_dir or "").split("/") if p]
    if parts and parts[0] == OLD_WRAPPER:
        parts = parts[1:]
    proj, rest = (parts[0] if parts else ""), "/".join(parts[1:])
    return "/".join(x for x in (proxy_folder(proj), "_player", mirror(rest)) if x)


def map_proxy_rel(rel, projects):
    """An OLD proxy path (relative to the volume) -> its new path, or None when it is not an old proxy path or its project is not in `projects`.
    Old shapes: [_DIT-OFFLOADS/]_DIT-PROXIES/_player/[_DIT-OFFLOADS/]<project>/<rest>"""
    parts = [p for p in (rel or "").split("/") if p]
    if parts and parts[0] == OLD_WRAPPER:
        parts = parts[1:]
    if len(parts) < 3 or parts[0] != OLD_PROXIES or parts[1] != "_player":
        return None
    parts = parts[2:]
    if parts and parts[0] == OLD_WRAPPER:
        parts = parts[1:]
    if len(parts) < 2 or parts[0] not in projects:
        return None
    return "/".join([parts[0], PROXY_DIR, "_player", mirror("/".join(parts[1:]))])


# ---------------------------------------------------------------------------------------------------------------- the migration
class _Journal:
    def __init__(self, batch):
        self.batch, self.ops = batch, []

    def add(self, **op):
        self.ops.append(op)
        audit.log("project_root_" + op["t"], batch=self.batch, **{k: v for k, v in op.items() if k != "t"})

    def save(self):
        d = config.path("migrations")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "project-root-%s.json" % self.batch)
        with open(p, "w") as f:
            json.dump({"batch": self.batch, "ops": self.ops}, f, indent=1)
        db.set_setting(SETTING_LAST, {"batch": self.batch, "path": p, "ts": db.now(), "ops": len(self.ops)})
        return p


def _isdir(p):
    return os.path.isdir(p) and not os.path.islink(p)


def _mk(root, rel, jr):
    """Create rel below root one level at a time (never through a link), journalling what was created."""
    cur = root
    for s in [x for x in rel.split("/") if x]:
        cur = os.path.join(cur, s)
        if os.path.lexists(cur):
            if not _isdir(cur):
                raise OSError("%s exists and is not a folder" % cur)
            continue
        os.mkdir(cur)
        jr.add(t="mkdir", path=cur)


def _mv(src, dst, jr):
    if os.path.lexists(dst):
        raise FileExistsError(dst)
    os.rename(src, dst)                       # same volume: a rename, nothing copied
    jr.add(t="mv", src=src, dst=dst)


def _db_set(jr, table, key, col, old, new):
    jr.add(t="db", table=table, key=key, col=col, old=old, new=new)


def _apply_db(table, key, col, val):
    if table == "job_dest":
        db.run("UPDATE job_dest SET %s=? WHERE job_id=? AND role=?" % col, (val, key[0], key[1]))
    elif table == "job":
        db.run("UPDATE job SET rel_dest=? WHERE id=?", (val, key[0]))
    elif table == "pjob_clip":
        db.run("UPDATE pjob_clip SET out_rel=? WHERE pjob=? AND job_id=? AND rel=?", (val, key[0], key[1], key[2]))
    elif table == "clip_proxy":
        from . import proxy
        proxy.set_state(key[0], key[1], rel=val)


def _roots(roots):
    if roots:
        return list(roots)
    out = []
    for r in db.q("SELECT DISTINCT root FROM job_dest WHERE root IS NOT NULL AND role!='D'"):
        if r["root"] and r["root"] not in out:
            out.append(r["root"])
    return out


def status(roots=None):
    """What is still in the old layout, per connected drive (read only). -> {root: {...}}"""
    out = {}
    for root in _roots(roots):
        if guard.prove(root):
            continue
        w = os.path.join(root, OLD_WRAPPER)
        old = {"wrapper": _isdir(w), "projects": [], "proxies": _isdir(os.path.join(root, OLD_PROXIES)) or _isdir(os.path.join(w, OLD_PROXIES))}
        if old["wrapper"]:
            old["projects"] = sorted(n for n in os.listdir(w) if not n.startswith(("_", ".")) and _isdir(os.path.join(w, n)))
        out[root] = old
    return out


def migrate(roots=None, dry_run=False, verify=True):
    """Move the old layout to the new one on the given drives (default: every drive a job copied to). -> {"batch", "drives": {root: {...}}, "journal"}.
    A project whose name already exists at the drive root is NOT moved (reported under "collisions"); nothing is ever merged."""
    from . import mhl
    batch = time.strftime("%Y%m%d-%H%M%S")
    jr = _Journal(batch)
    report = {"batch": batch, "dry_run": bool(dry_run), "drives": {}}
    known = {p["name"] for p in db.q("SELECT name FROM project")}
    for root in _roots(roots):
        res = {"moved": [], "collisions": [], "errors": [], "docs": [], "proxies": [], "removed_dirs": [], "left": [], "mhl": [], "repathed": 0}
        report["drives"][root] = res
        why = guard.prove(root)
        if why:
            res["errors"].append("drive not usable: %s" % why)
            continue
        wrap = os.path.join(root, OLD_WRAPPER)
        moved_projects = set()
        # A. the project folders leave the wrapper
        if _isdir(wrap):
            for n in sorted(os.listdir(wrap)):
                src, dst = os.path.join(wrap, n), os.path.join(root, n)
                if n.startswith(("_", ".")) or not _isdir(src):
                    continue
                if os.path.lexists(dst):
                    res["collisions"].append("%s already exists at the drive root: %s was NOT moved" % (n, os.path.join(OLD_WRAPPER, n)))
                    continue
                if dry_run:
                    res["moved"].append(n); moved_projects.add(n); continue
                try:
                    _mv(src, dst, jr)
                    res["moved"].append(n); moved_projects.add(n)
                except OSError as e:
                    res["errors"].append("%s: %s" % (n, e))
        # projects at the root that the app knows (an earlier run, or a project that was already at the root)
        at_root = {n for n in known if _isdir(os.path.join(root, n))}
        todo = sorted(moved_projects | at_root)
        # B. reports and hand-offs into 01-DOCs
        for p in todo:
            for old, new in ((OLD_REPORTS, REPORTS_DIR), (OLD_HANDOVER, HANDOVER_DIR)):
                src, dst = os.path.join(root, p, old), os.path.join(root, p, new)
                if not _isdir(src) and not (dry_run and p in moved_projects and _isdir(os.path.join(wrap, p, old))):
                    continue
                if os.path.lexists(dst):
                    res["collisions"].append("%s/%s already exists: %s/%s was NOT moved" % (p, new, p, old))
                    continue
                if dry_run:
                    res["docs"].append("%s/%s -> %s/%s" % (p, old, p, new)); continue
                try:
                    _mk(root, "%s/%s" % (p, os.path.dirname(new)), jr)
                    _mv(src, dst, jr)
                    res["docs"].append("%s/%s -> %s/%s" % (p, old, p, new))
                except OSError as e:
                    res["errors"].append("%s/%s: %s" % (p, old, e))
        # C. proxies: every folder with files under the old _player tree
        for pdir in (os.path.join(wrap, OLD_PROXIES), os.path.join(root, OLD_PROXIES)):
            base = os.path.join(pdir, "_player")
            if not _isdir(base):
                continue
            for dp, dn, fn in os.walk(base):
                if dp == base or not [f for f in fn if not f.startswith(".")]:
                    continue
                relold = os.path.relpath(dp, root)
                # the project may have just moved (dry run: not yet): map against the known set
                new = map_proxy_rel(relold, set(todo))
                dn[:] = []
                if not new:
                    res["left"].append("%s (no project folder for it)" % relold)
                    continue
                dst = os.path.join(root, new)
                if os.path.lexists(dst):
                    res["collisions"].append("%s already exists: proxies from %s were NOT moved" % (new, relold))
                    continue
                if dry_run:
                    res["proxies"].append("%s -> %s" % (relold, new)); continue
                try:
                    _mk(root, os.path.dirname(new), jr)
                    _mv(dp, dst, jr)
                    res["proxies"].append("%s -> %s" % (relold, new))
                except OSError as e:
                    res["errors"].append("%s: %s" % (relold, e))
        # D. DB paths follow the folders
        if not dry_run:
            res["repathed"] = _repath(root, set(moved_projects), jr)
        # E. empty leftovers (empty folders only)
        if not dry_run:
            for p in todo:
                res["removed_dirs"] += _drop(os.path.join(root, p, "_UNRESOLVED"), jr)
            for pdir in (os.path.join(wrap, OLD_PROXIES), os.path.join(root, OLD_PROXIES)):
                res["removed_dirs"] += _drop(pdir, jr)
            res["removed_dirs"] += _drop(wrap, jr)
            for leftover in (wrap, os.path.join(root, OLD_PROXIES)):
                if os.path.lexists(leftover):
                    res["left"].append("%s is not empty, left as it is" % os.path.relpath(leftover, root))
        res["partial_duplicates"] = [x for p in todo for x in partial_duplicates(root, p)]       # listed, never touched
        # F. ascmhl diff on every moved card folder
        if verify and not dry_run:
            seen = set()
            for d in db.q("SELECT job_id, role, rel_dir FROM job_dest WHERE root=? AND state='complete' AND role!='D' ORDER BY job_id, role", (root,)):
                if project_of(d["rel_dir"]) not in moved_projects or d["rel_dir"] in seen:
                    continue
                seen.add(d["rel_dir"])
                p = os.path.join(root, d["rel_dir"])
                if os.path.isdir(p) and _partial(p) and not os.path.isdir(os.path.join(p, "ascmhl")):
                    res["mhl"].append({"job": d["job_id"], "role": d["role"], "rel_dir": d["rel_dir"], "ok": None, "note": "partial duplicate (no ascmhl, *.partial files): left for his decision"})
                    continue
                ok, txt = mhl.official_check(p) if os.path.isdir(p) else (False, "folder missing")
                res["mhl"].append({"job": d["job_id"], "role": d["role"], "rel_dir": d["rel_dir"], "ok": ok, "note": (txt or "")[-300:]})
                audit.log("project_root_mhl", batch=batch, job=d["job_id"], rel_dir=d["rel_dir"], ok=ok)
    if not dry_run:
        report["journal"] = jr.save()
        try:
            from . import diskindex
            getattr(diskindex, "request_rescan", lambda *a, **k: None)()
        except Exception:
            log.exception("index refresh")
    return report


def _partial(p):
    """True when the folder holds a *.partial file (an unfinished copy)."""
    for _dp, _dn, fn in os.walk(p):
        if any(f.endswith(".partial") for f in fn):
            return True
    return False


def partial_duplicates(root, project):
    """Card folders of a project that still hold *.partial files and have no ascmhl: reported, never touched. -> [relative folder]"""
    out = []
    base = os.path.join(root, project)
    for dp, dn, fn in os.walk(base):
        if any(f.endswith(".partial") for f in fn) and not os.path.isdir(os.path.join(dp, "ascmhl")):
            out.append(os.path.relpath(dp, root))
            dn[:] = []
    return out


def _drop(path, jr):
    if not _isdir(path):
        return []
    gone = scratch.drop_empty_dirs(path)
    for g in gone:
        jr.add(t="rmdir", path=g)
    return gone


def _repath(root, moved_projects, jr):
    n = 0
    for d in db.q("SELECT job_id, role, rel_dir, mhl_path FROM job_dest WHERE root=?", (root,)):
        rd = d["rel_dir"] or ""
        if not rd.startswith(OLD_WRAPPER + "/") or project_of(rd) not in moved_projects:
            continue
        new = rd[len(OLD_WRAPPER) + 1:]
        old_abs, new_abs = os.path.join(root, rd), os.path.join(root, new)
        _apply_db("job_dest", (d["job_id"], d["role"]), "rel_dir", new); _db_set(jr, "job_dest", [d["job_id"], d["role"]], "rel_dir", rd, new)
        mp = d.get("mhl_path")
        if mp and mp.startswith(old_abs):
            nm = new_abs + mp[len(old_abs):]
            _apply_db("job_dest", (d["job_id"], d["role"]), "mhl_path", nm); _db_set(jr, "job_dest", [d["job_id"], d["role"]], "mhl_path", mp, nm)
        j = db.one("SELECT rel_dest FROM job WHERE id=?", (d["job_id"],)) or {}
        if (j.get("rel_dest") or "") == rd:
            _apply_db("job", (d["job_id"],), "rel_dest", new); _db_set(jr, "job", [d["job_id"]], "rel_dest", rd, new)
        n += 1
    projects = {p["name"] for p in db.q("SELECT name FROM project")}
    for c in db.q("SELECT job_id, rel, meta_json FROM clip WHERE meta_json LIKE '%_DIT-PROXIES%'"):
        try:
            pr = (json.loads(c["meta_json"] or "{}").get("proxy") or {})
        except ValueError:
            continue
        old = pr.get("rel")
        new = map_proxy_rel(old, projects) if old else None
        if new:
            # only the clips whose job lives on this drive
            if not db.one("SELECT 1 FROM job_dest WHERE job_id=? AND root=?", (c["job_id"], root)):
                continue
            _apply_db("clip_proxy", (c["job_id"], c["rel"]), "rel", new); _db_set(jr, "clip_proxy", [c["job_id"], c["rel"]], "rel", old, new); n += 1
    for c in db.q("SELECT pjob, job_id, rel, out_rel FROM pjob_clip WHERE out_root=? AND out_rel LIKE '%_DIT-PROXIES%'", (root,)):
        new = map_proxy_rel(c["out_rel"], projects)
        if new:
            _apply_db("pjob_clip", (c["pjob"], c["job_id"], c["rel"]), "out_rel", new); _db_set(jr, "pjob_clip", [c["pjob"], c["job_id"], c["rel"]], "out_rel", c["out_rel"], new); n += 1
    return n


# ---------------------------------------------------------------------------------------------------------------- undo
def last_batch():
    v = db.get_setting(SETTING_LAST, None)
    return v if isinstance(v, dict) else None


def undo(batch=None, verify=True):
    """Put everything of one migration batch back where it was: renames reversed (newest first), emptied folders re-made, DB paths restored. Nothing is copied or deleted.
    -> {"batch", "undone", "errors", "mhl"}"""
    from . import mhl
    lb = last_batch()
    path = os.path.join(config.path("migrations"), "project-root-%s.json" % batch) if batch else (lb or {}).get("path")
    if not path or not os.path.isfile(path):
        raise ValueError("no migration to undo")
    data = json.load(open(path))
    batch = data["batch"]
    if (db.get_setting("project_root_undone_" + batch, False)):
        raise ValueError("this migration was already undone")
    n, errors, roots = 0, [], set()
    for op in reversed(data["ops"]):
        try:
            if op["t"] == "mv":
                if os.path.lexists(op["src"]):
                    raise FileExistsError(op["src"])
                os.makedirs(os.path.dirname(op["src"]), exist_ok=True) if not os.path.isdir(os.path.dirname(op["src"])) else None
                os.rename(op["dst"], op["src"])
            elif op["t"] == "rmdir":
                if not os.path.isdir(op["path"]):
                    os.makedirs(op["path"])
            elif op["t"] == "mkdir":
                scratch.drop_empty_one(op["path"])
            elif op["t"] == "db":
                _apply_db(op["table"], tuple(op["key"]), op["col"], op["old"])
            n += 1
            audit.log("project_root_undo", batch=batch, op=op["t"], **{k: v for k, v in op.items() if k in ("src", "dst", "path")})
        except (OSError, ValueError) as e:
            errors.append("%s: %s" % (op.get("src") or op.get("path") or op.get("table"), e))
    db.set_setting("project_root_undone_" + batch, True)
    out = {"batch": batch, "undone": n, "errors": errors, "mhl": []}
    if verify:
        seen = set()
        for d in db.q("SELECT job_id, role, root, rel_dir FROM job_dest WHERE state='complete' AND role!='D' AND root IS NOT NULL AND rel_dir LIKE ?", (OLD_WRAPPER + "/%",)):
            p = os.path.join(d["root"], d["rel_dir"])
            if p in seen or not os.path.isdir(p):
                continue
            seen.add(p)
            if _partial(p) and not os.path.isdir(os.path.join(p, "ascmhl")):
                out["mhl"].append({"job": d["job_id"], "role": d["role"], "rel_dir": d["rel_dir"], "ok": None, "note": "partial duplicate, left for his decision"})
                continue
            ok, txt = mhl.official_check(p)
            out["mhl"].append({"job": d["job_id"], "role": d["role"], "rel_dir": d["rel_dir"], "ok": ok})
    return out
