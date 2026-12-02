"""SYNC+ exports (spec section 11, 12): the preview with its warnings, the export folder guard, and the export job around dit/nle.py. Writes only the app data folder and the export
folder the person chose; every source stays read-only."""
from __future__ import annotations
import collections, json, os, re, secrets, threading, time
from . import config, db, export, guard, names, nle, avsync

TARGETS = {"resolve": "DaVinci Resolve", "premiere": "Premiere Pro", "avid": "Avid Media Composer", "fcpx": "Final Cut Pro", "edl": "EDL"}
TRACK_NAMES_TEXT = "Track names are in the file. Whether your editing software shows them on the track header is checked on first import."
CARD_MARKS = ("DCIM", "PRIVATE", "CONTENTS", "XDROOT", "BPAV", "AVF_INFO", "CLIP", "MP_ROOT", "ARRI", "RDM")        # a camera card's root
JOBS: dict = {}
_lock = threading.Lock()


class Refused(Exception):
    code = 409


def _stem(pid):
    return export._safe((db.one("SELECT name FROM project WHERE id=?", (pid,)) or {}).get("name") or "session")


def source_roots(pid=None):
    sql = "SELECT DISTINCT d.root FROM job j JOIN job_dest d ON d.job_id=j.id AND d.role='A'" + (" WHERE j.project_id=?" if pid is not None else "")
    return [os.path.realpath(r["root"]) for r in db.q(sql, (pid,) if pid is not None else ())]


def _top_volume(real):
    vols = os.path.realpath(config.VOLUMES).rstrip("/") + "/"
    if real.startswith(vols):
        return real[len(vols):].split("/")[0]
    return None


def folder_check(pid, folder):
    """-> None, or the plain sentence why this export folder is refused. A folder that is the same as, inside, or an ANCESTOR of a source root; SYNC+'s own data folder; iCloud Drive;
    a camera card; any excluded / system / drive-copy volume (the Drive-copy volume and any cloud mirror included) is never written to."""
    if not folder or not isinstance(folder, str) or not os.path.isabs(folder):
        return "Choose a full folder path."
    real = os.path.realpath(folder)
    try:
        from . import syncplus
        if config.SYNC_ONLY and syncplus._inside(real, syncplus.folder()):
            return "Choose a folder that is not SYNC+'s own data folder."
    except RuntimeError:
        pass
    for r in source_roots(pid):
        if real == r or real.startswith(r.rstrip("/") + "/") or r.startswith(real.rstrip("/") + "/"):
            return "Choose a folder that is not one of your media folders."
    if "/Library/Mobile Documents/" in real or real.endswith("/Library/Mobile Documents") or "com~apple~CloudDocs" in real:
        return "Choose a folder that is not in iCloud Drive."
    if config.on_google_drive(real):
        return "Choose a folder that is not on the Google Drive mirror."
    top = _top_volume(real)
    if top is not None:
        if guard.is_drive_copy(top) or guard.excluded_name(top) or guard.system_volume_name(top):
            return "%s is excluded (never written to)." % top
        vroot = os.path.join(os.path.realpath(config.VOLUMES), top)
        if guard.excluded_uuid(guard.volume_uuid(vroot)):
            return "%s is excluded (never written to)." % top
        if export.on_camera_card(vroot):
            return "Choose a folder that is not on a camera card."
    return None


def default_folder(pid):
    base = os.environ.get("DIT_SYNC_EXPORT_ROOT") or os.path.join(os.path.expanduser("~"), "Movies", "2T5 SYNC+", "Exports")
    return os.path.join(base, _stem(pid))


def _make_default(folder):
    """Create the default folder (and only that) and put the marker in it, so a later drop of its parent skips it."""
    os.makedirs(folder, exist_ok=True)
    mk = os.path.join(folder, ".2t5-sync-plus-output")
    if not os.path.exists(mk):
        with open(mk, "w") as f:
            f.write("2T5 SYNC+ export folder\n")


def _scope(pid, body):
    if body.get("scope") == "selected" or body.get("clips"):
        clips = []
        for c in body.get("clips") or []:
            if isinstance(c, str):
                j, _, rel = c.partition("|")
                if not j.strip().isdigit():
                    raise ValueError("That clip choice is not valid.")
                clips.append({"job_id": int(j), "rel": rel})
            else:
                clips.append({"job_id": int(c["job_id"]), "rel": c["rel"]})
        if not clips:
            raise ValueError("no clips chosen")
        return {"kind": "clip", "clips": clips}
    return {"kind": "project", "id": int(pid)}


def _opts(body):
    keys = ("names", "drift", "not_placed", "track_attr", "channels_on", "media", "omit_camera_sound", "one_per_rate", "unsynced_to_end")
    o = {k: body[k] for k in keys if k in body}
    o.setdefault("track_attr", True)                              # on by default in SYNC+ (spec 7.1)
    o.setdefault("drift", "correct")                              # like PluralEyes' Correct Drift, a drifting take stays in sync over its whole overlap
    o.setdefault("media", db.get_setting("media_mode", "raw"))
    return o


def preview(pid, q):
    target = q.get("target") or "resolve"
    if target not in TARGETS:
        raise ValueError("target must be one of: " + ", ".join(TARGETS))
    cl = q.get("clips") or ""
    cl = [c for c in cl if c] if isinstance(cl, (list, tuple)) else [c for c in re.split(r",(?=\s*\d+\|)", cl) if c]          # keys are "<job>|<rel>" joined by commas: split only where a new key starts, so a comma inside a file name survives
    body = {**{k: v for k, v in q.items()}, "clips": cl or None}
    scope = _scope(pid, {k: v for k, v in body.items() if v})
    opts = nle.clean_options(_opts(q))
    days, skipped, info = nle.collect(scope, opts, sync_plus=True)
    items = [i for v in days.values() for i in v]
    stem = _stem(pid)
    flavor = "fcpxml" if (q.get("resolve_flavor") == "fcpxml") else "xml"
    files = {"resolve": ["%s - Resolve.%s" % (stem, flavor)], "premiere": ["%s - Premiere.xml" % stem], "avid": ["%s.ale" % stem, "%s.aaf" % stem],
             "fcpx": ["%s - Final Cut Pro.fcpxml" % stem], "edl": ["%s.edl" % stem]}[target]        # only the timeline file(s): plain XML export
    rate_n = collections.Counter(i["fps"] for i in items)
    warns = []

    def w(id_, text, n=1):
        warns.append({"id": id_, "text": text, "n": n})
    nd = [i for i in items if i.get("link_mode") in ("raw (no dailies)",)]
    if opts["media"] == "dailies" and nd:
        w("no_dailies", ("%d clips have no dailies: playing RAW." % len(nd)) if len(nd) != 1 else "1 clip has no dailies: playing RAW.", len(nd))
    if len(rate_n) > 1:
        w("mixed_rates", "Clips have different frame rates (%s). The sequence uses the most common rate. Use One sequence per frame rate to keep each." % ", ".join("%g" % r for r in sorted(rate_n)), len(rate_n))
    drifting = [i for i in items for lk in i["links"] if lk.get("drift_flag")]
    if drifting and opts["drift"] == "correct":
        w("drift", "Drift over a frame on %s: each gets a drift-corrected copy of the recorder sound, saved in a new folder beside the export (the recorder files are not touched)." % ", ".join(sorted({i["file"] for i in drifting})[:4]), len(drifting))
    elif drifting:
        w("drift", "Drift over a frame was corrected as separate pieces of sound: %s. Delete the cuts to undo it." % ", ".join(sorted({i["file"] for i in drifting})[:4]), len(drifting))
    from . import synclanes
    lm = synclanes.model(pid)
    if lm["no_track"]:
        w("no_track", "%d clips have no track. They are exported after the camera tracks, in a track named No track." % len(lm["no_track"]), len(lm["no_track"]))
    off = [b for t in lm["tracks"]["video"] + lm["tracks"]["sound"] for b in t["clips"] if b["offline"]] + [b for b in lm["no_track"] if b["offline"]]
    ch = [b for t in lm["tracks"]["video"] + lm["tracks"]["sound"] for b in t["clips"] if b["changed"]]
    if off:
        w("offline", "%d files are offline." % len(off), len(off))
    if ch:
        w("changed", "Changed since it was added: %d files. Refresh changed files first." % len(ch), len(ch))
    vols = sorted({_top_volume(os.path.realpath(i["path"])) for i in items if _top_volume(os.path.realpath(i["path"]))})
    for v in vols:
        w("removable", "This media is on %s. Keep it connected, or relink after you copy it." % v)
    hp = [i for i in items for lk in i["links"] if lk.get("no_evidence")]
    if hp:
        w("hand_pair_no_proof", "%d clips were paired by hand with no proof of the offset." % len(hp), len(hp))
    low = [i for i in items for lk in i["links"] if lk.get("confidence", 1) < 0.7 and not lk.get("no_evidence")]
    if low:
        w("low_confidence", "%d clips have a sound link with confidence below 0.7." % len(low), len(low))
    if opts["track_attr"]:
        w("track_names_unverified", TRACK_NAMES_TEXT)
    for t in lm["warnings"]:
        w("one_track", t)
    seq_fps = nle.seq_rate(items) if items else None
    last = (db.get_setting("nle_names_version", {}) or {}).get(str(pid))
    return {"target": target, "files": files, "link_to": opts["media"], "warnings": warns, "rates": [{"fps": r, "n": n} for r, n in sorted(rate_n.items())], "sequence_fps": seq_fps,
            "can_split_by_rate": len(rate_n) > 1, "folder": db.get_setting("export_folder", "") or default_folder(pid), "track_names": TRACK_NAMES_TEXT if opts["track_attr"] else "",
            "stale_names": names.stale_count(pid, last) if last is not None else 0, "clips": len(items), "skipped": len(skipped)}


# ---------------------------------------------------------------------------------------------------------------- the job
def start(pid, body):
    target = body.get("target") or "resolve"
    if target not in TARGETS:
        raise ValueError("target must be one of: " + ", ".join(TARGETS))
    folder = body.get("folder") or db.get_setting("export_folder", "") or ""
    made_default = False
    if not folder:
        folder = default_folder(pid)
        made_default = True
    why = folder_check(pid, folder)
    if why:
        raise ValueError(why)
    if made_default:
        _make_default(folder)
    elif not os.path.isdir(folder):
        raise ValueError("That folder does not exist. It is not created for you.")
    free = guard.free_bytes(folder)
    if free is not None and free < 1.2 * (8 << 20):                       # the output is a few MB; the check exists mainly for the boot disk
        raise ValueError("There is not enough free space in that folder's drive.")
    spec = {"target": target, "scope": _scope(pid, body), "folder": folder, "resolve_flavor": body.get("resolve_flavor") or "xmeml",
            "path_prefix": body.get("path_prefix") or None, "sync_plus": True, **_opts(body)}
    jid = "x" + secrets.token_hex(6)
    job = {"id": jid, "state": "running", "pct": 0.0, "files": [], "warnings": [], "recheck": "", "relink_note": "", "cancel": False, "pid": pid}
    with _lock:
        JOBS[jid] = job
    threading.Thread(target=_run, args=(job, spec), daemon=True, name="sp-export-" + jid).start()
    return {"export": jid}


def _run(job, spec):
    try:
        if job["cancel"]:
            job["state"] = "cancelled"
            return
        job["pct"] = 0.2
        res = nle.run(spec)
        if job["cancel"]:
            job["state"] = "cancelled"                                     # the files of this run stay where they are: nothing is deleted
            job["warnings"].append("Cancelled after the files were written; they are kept.")
        job["pct"] = 1.0
        job["files"] = [{"name": os.path.basename(p), "path": p, "bytes": os.path.getsize(p) if os.path.exists(p) else 0} for p in res["files"]]
        job["warnings"] += res["warnings"]
        ck = res.get("checks") or {}
        bad = [i for i in (ck.get("items") or []) if not i.get("ok", True)] if isinstance(ck.get("items"), list) else []
        n_bad = len(bad) or len(ck.get("problems") or []) or 1
        job["recheck"] = "Sound offsets re-checked to the frame: all match." if ck.get("ok") else "Sound offsets re-checked to the frame: %d to look at." % n_bad
        job["relink_note"] = "The project file points at your media where it is now. If you move the media, relink it in Resolve, Premiere or Avid."
        job["names_stale"] = res.get("names_stale")
        job["drift"] = res.get("drift") or []
        if job["state"] == "running":
            job["state"] = "done"
    except (ValueError, KeyError) as e:
        job["state"], job["error"] = "error", str(e.args[0] if e.args else e)
    except Exception as e:
        job["state"], job["error"] = "error", "Export failed: %s" % type(e).__name__


def status(jid):
    j = JOBS.get(jid)
    if not j:
        raise Refused("No such export")
    return {k: v for k, v in j.items() if k not in ("cancel", "pid")}


def cancel(jid):
    j = JOBS.get(jid)
    if not j:
        raise Refused("No such export")
    j["cancel"] = True
    return {"ok": True}


def exported_paths():
    return {f["path"] for j in JOBS.values() for f in j.get("files", [])}


def install():
    nle.FOLDER_CHECK = lambda spec, folder: folder_check(_pid_of(spec), folder)


def _pid_of(spec):
    sc = spec.get("scope") or {}
    if sc.get("kind") == "project":
        return int(sc["id"])
    if sc.get("clips"):
        r = db.one("SELECT project_id FROM job WHERE id=?", (int(sc["clips"][0]["job_id"]),))
        return r["project_id"] if r else None
    return None
