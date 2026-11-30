"""The player proxy (2026-11-08): one browser-playable H.264 file per TAKE, made in the background after the offload by the same engine and queue as the dailies maker
(dit/dailies.py; this is its internal "player" preset, queue kind "player").

  * one proxy per TAKE: chaptered / split takes (GoPro GH01.., Sony C0001 + C0002, RED _001/_002 ...) are joined into one file for playback
  * H.264 high, yuv420p, 1080p (or the source height when smaller), source frame rate kept, camera audio as AAC stereo, a real timecode track (= the source's first timecode),
    `+faststart`, a keyframe every 12 frames so scrubbing and frame stepping are quick
  * RAW goes through the vendor decoder with its own RAW-to-Rec.709 (Blackmagic RAW SDK today; REDline / art-cmd when installed): never Resolve
  * files a browser plays by itself (H.264 8-bit 4:2:0 in mp4 / mov with AAC or no audio, one file) get NO proxy: they are played directly
  * where: `_DIT-PROXIES/_player/<the copy's folder>/<clip>.mp4` at the root of the job's FIRST destination drive (copy A, else B ...), never an excluded volume, never the Drive-copy volume, never the boot
    disk. On a configured system volume (a configured system volume) it sits under the `_DIT-OFFLOADS` folder like everything else written there.
  * never in the way of a copy (the queue waits while a card copies, background QoS, battery-aware: see dailies.py / power.py)
  * state lives in the clip's metadata (`meta_json.proxy`), so it syncs between the two Macs like every other clip field; a Mac without the file says "on other Mac"
Setting `make_proxies` (default ON). Only jobs finished after the setting `proxy_since` are queued by themselves; older clips are built on request."""
from __future__ import annotations
import json, logging, os, re, subprocess, threading, time, urllib.parse
from . import config, db, guard, node, takes, decoders, meta, projroot

log = logging.getLogger("dit.proxy")
FOLDER = "_DIT-PROXIES"            # the OLD drive-level folder (proxies now sit in <project>/00-ASSETs/05-PROXIES); kept for the migration and the leftovers sweep
NATIVE_EXT = {".mp4", ".m4v", ".mov"}
NATIVE_AUDIO = {None, "aac", "mp3"}


# ---------------------------------------------------------------------------------------------------------------- ids
def clip_id(job_id, rel):
    return "%d~%s" % (int(job_id), urllib.parse.quote(rel, safe=""))


def parse_id(cid):
    m = re.match(r"^(\d+)[~:](.+)$", cid)                  # the id is used verbatim in the URL path: only the rel part is percent-decoded
    if not m:
        raise ValueError("a clip id looks like <job_id>~<url-encoded rel>")
    return int(m.group(1)), urllib.parse.unquote(m.group(2))


# ---------------------------------------------------------------------------------------------------------------- the take of a clip
def _metas(job_id):
    return {r["rel"]: json.loads(r["meta_json"] or "{}") for r in db.q("SELECT rel, meta_json FROM clip WHERE job_id=?", (job_id,))}


def take_of(job_id, rel):
    """-> (members in order, take dict or None, metas). A later chapter resolves to its whole take."""
    metas = _metas(job_id)
    if rel not in metas:
        raise KeyError("no such clip")
    files = [{"rel": r, "size": metas[r].get("size") or 0, "tech": metas[r].get("technical") or {}} for r in sorted(metas)]
    for tk in takes.group(files):
        if rel in tk["members"]:
            return [m for m in tk["members"] if m in metas], tk, metas
    return [rel], None, metas


def member_tech(job_id, rel, metas):
    """Technical info of one member as the player uses it: the stored metadata, completed from the vendor tool for RAW clips whose stored copy is thin (offloaded before the decoder existed)."""
    t = (metas.get(rel) or {}).get("technical") or {}
    if t.get("fps") and t.get("duration") and t.get("width"):
        return t
    p = source_path(job_id, rel)
    if not p:
        return t
    fam = decoders.family(p, t)
    return _tech_of(p, t, fam) if fam in ("braw", "r3d", "arri") else t


def frames_of(tech):
    try:
        return max(1, int(round(float(tech["duration"]) * float(tech["fps"]))))
    except (KeyError, TypeError, ValueError):
        return None


def source_path(job_id, rel):
    from . import avsync
    return avsync.media_path(job_id, rel)


def is_native(tech, path):
    """Can a browser play this file as it is?"""
    t = tech or {}
    if os.path.splitext(path)[1].lower() not in NATIVE_EXT:
        return False
    if t.get("codec") != "h264" or t.get("pix_fmt") != "yuv420p":
        return False
    a = (t.get("audio") or "").split(" ")[0] or None
    return a in NATIVE_AUDIO


def _ffprobe_json(path):
    fp = decoders.ffprobe()
    if not fp:
        return {}
    try:
        r = subprocess.run([fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], capture_output=True, timeout=60)
        return json.loads(r.stdout.decode() or "{}") if r.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def _tech_of(path, rec_tech, fam):
    """Technical info of a member: the stored metadata, completed from the SDK for Blackmagic RAW when the stored one is thin."""
    t = dict(rec_tech or {})
    if fam in ("braw", "r3d", "arri") and (not t.get("fps") or not t.get("duration") or not t.get("width")):
        bi = {"braw": decoders.braw_info, "r3d": decoders.r3d_info, "arri": decoders.arri_info}[fam](path)
        if bi and bi.get("fps"):
            t.update(fps=bi["fps"], width=bi["width"], height=bi["height"], duration=bi["frames"] / bi["fps"], timecode=bi.get("timecode") or t.get("timecode"),
                     codec={"braw": "braw", "r3d": "r3d", "arri": "arriraw"}[fam], raw_family=fam if fam != "braw" else t.get("raw_family"))
            if fam != "braw":
                t.update(reel=bi.get("reel") or t.get("reel"), camera=bi.get("camera_type") or t.get("camera"))
    return t


# ---------------------------------------------------------------------------------------------------------------- state in meta_json
def get_state(job_id, rel):
    c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
    return dict((json.loads(c["meta_json"] or "{}").get("proxy") or {})) if c else {}


def set_state(job_id, clip_rel, **kw):
    def fn(m):
        p = dict(m.get("proxy") or {})
        p.update(kw)
        p["updated"] = db.now()
        p["by"] = max(node.slot(), 0)
        m["proxy"] = p
    try:
        return db.update_meta(job_id, clip_rel, fn)["proxy"]
    except KeyError:
        return {}


def proxy_file(job_id, rel):
    """Absolute path of the ready proxy on a drive connected to THIS Mac, or None."""
    st = get_state(job_id, rel)
    if st.get("state") != "ready" or not st.get("rel"):
        return None
    for d in db.q("SELECT root FROM job_dest WHERE job_id=? AND root IS NOT NULL ORDER BY role", (job_id,)):
        p = os.path.join(d["root"], st["rel"])
        if os.path.isfile(p):
            return p
    return None


# ---------------------------------------------------------------------------------------------------------------- where it goes
def _prove(root):
    """None when `root` may hold proxies: a proven DIT drive (mounted, not the boot disk, sentinel), never a system or protected volume, never the Drive-copy volume (the live Drive mirror)."""
    why = guard.prove(root)
    if why:
        return why
    if guard.is_drive_copy(os.path.basename(root.rstrip("/"))):
        return guard.PROTECTED_DRIVE_TEXT
    return None


def target_for(job_id):
    """The job's first usable destination: (job_dest row, root, folder rel) or (None, None, reason). Copy A wins, then the next."""
    why_not = []
    for d in db.q("SELECT * FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL AND role!='D' ORDER BY role", (job_id,)):
        why = _prove(d["root"])
        if why:
            why_not.append("%s: %s" % (d["role"], why))
            continue
        if guard.free_bytes(d["root"]) < 2 * 1024 ** 3:
            why_not.append("%s: under 2 GB free" % d["role"])
            continue
        if projroot.old_layout_holds(d["root"], projroot.project_of(d.get("rel_dir"))):
            why_not.append("%s: the project is still in the old _DIT-OFFLOADS layout on this drive" % d["role"])
            continue
        return d, d["root"], projroot.proxy_folder(projroot.project_of(d.get("rel_dir")))        # <project>/00-ASSETs/05-PROXIES
    return None, None, "no usable copy drive connected (%s)" % ("; ".join(why_not) or "none complete")


# ---------------------------------------------------------------------------------------------------------------- the build (runs inside the queue worker)
PROGRESS = {}


def request(job_id, rel, now=False):
    """Queue the player proxy of the take that holds `rel` (now = at the top of the queue). -> the stored state."""
    from . import dailies
    members, _tk, _m = take_of(job_id, rel)
    first = members[0]
    st = get_state(job_id, first)
    if st.get("state") in ("building", "queued") and not now:
        return st
    dailies.create_job(dailies.BUILTIN["player"], [(job_id, first)], kind="player", name="Player proxy", auto=not now, top=now)
    return set_state(job_id, first, state="queued", reason=None)


def build_player(job_id, rel, runner):
    """Make the player proxy of one take. -> {ok, reason, bytes}. Raises dailies.Stopped when stopped."""
    from . import dailies
    members, tk, metas = take_of(job_id, rel)
    first = members[0]
    paths = [(m, source_path(job_id, m)) for m in members]
    miss = [m for m, p in paths if not p]
    if miss:
        r = "the media is not on a drive connected to this Mac (%s)" % os.path.basename(miss[0])
        set_state(job_id, first, state="failed", reason=r)
        return {"ok": False, "reason": r}
    fam = decoders.family(paths[0][1], metas[first].get("technical"))
    if fam != "ffmpeg" and not decoders.can_decode(fam):
        st = "needs_decoder" if fam in ("braw", "r3d", "arri") else "unsupported"
        set_state(job_id, first, state=st, reason=decoders.note_for(fam))
        from . import firstrun
        return {"ok": False, "reason": decoders.note_for(fam), "needs": firstrun.gate(fam) if fam in ("braw", "r3d", "arri") else None}
    if fam == "ffmpeg" and not decoders.ffmpeg():
        set_state(job_id, first, state="failed", reason="the bundled ffmpeg is missing or failed its checksum")
        return {"ok": False, "reason": "the bundled ffmpeg is missing or failed its checksum"}
    facts = []
    for m, p in paths:
        facts.append(dailies.source_facts(job_id, m))
    if len(members) == 1 and is_native(facts[0]["tech"], paths[0][1]):
        set_state(job_id, first, state="native", reason=None)
        return {"ok": True, "reason": None}
    d, root, folder = target_for(job_id)
    if d is None:
        set_state(job_id, first, state="failed", reason=folder)
        return {"ok": False, "reason": folder}
    out_rel = "/".join(x for x in (projroot.player_dir(d.get("rel_dir")), os.path.splitext(first)[0] + ".mp4") if x)
    out = os.path.join(root, out_rel)
    try:
        guard.safe_mkdirs(root, os.path.dirname(out_rel))
    except (guard.GuardError, OSError) as e:
        set_state(job_id, first, state="failed", reason="cannot make the proxy folder: %s" % e)
        return {"ok": False, "reason": str(e)}
    set_state(job_id, first, state="building", reason=None, role=d["role"], rel=out_rel, members=len(members))
    preset = dailies.normalize(dailies.BUILTIN["player"])
    parts, chapters, start, err, tc0 = [], [], 0, None, facts[0]["tc"]
    try:
        for i, f in enumerate(facts):
            tgt = out if len(members) == 1 else out[:-4] + ".c%d.mp4" % i
            r = dailies.encode_clip(f, preset, tgt, runner, verify=False)
            if not r.get("ok"):
                err = r.get("reason") or "encode failed"
                break
            parts.append(tgt)
            n = r.get("frames") or f["frames"] or 0
            chapters.append({"file": f["rel"], "start_frame": start, "frames": n})
            start += n
        if not err and len(parts) > 1 and any(c in p for p in parts for c in "\r\n\x00"):
            err = "a file name with a line break in it cannot be joined into one proxy"        # the join list has one line per file: a break in a name would add a line of its own
        if not err and len(parts) > 1:
            lst = out + ".list.txt"
            with open(lst, "w") as fh:
                for p in parts:
                    fh.write("file '%s'\n" % p.replace("'", "'\\''"))
            joined = out[:-4] + ".join.mp4"
            argv = [decoders.ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-metadata:s:v:0", "timecode=%s" % (tc0 or "00:00:00:00"), "-movflags", "+faststart", joined]
            err = runner.run(None, argv, None)
            for x in (lst,):
                dailies._unlink(x)
            if not err:
                os.rename(joined, out)
            else:
                dailies._unlink(joined)
        elif not err and parts and parts[0] != out:
            os.rename(parts[0], out)
    except dailies.Stopped:
        err = "stopped"
        raise
    finally:
        for p in parts:
            if p != out:
                dailies._unlink(p)
        if err:
            dailies._unlink(out)
            if err == "stopped":
                set_state(job_id, first, state="queued", reason=None)
    if err:
        set_state(job_id, first, state="failed", reason=err[-300:])
        return {"ok": False, "reason": err[-300:]}
    pj = _ffprobe_json(out)
    v = next((s for s in pj.get("streams", []) if s.get("codec_type") == "video"), {})
    tcv = next((s.get("tags", {}).get("timecode") for s in pj.get("streams", []) if s.get("tags", {}).get("timecode")), None)
    set_state(job_id, first, state="ready", reason=None, role=d["role"], rel=out_rel, w=v.get("width"), h=v.get("height"), fps=meta._fps(v.get("avg_frame_rate") or "0/0"), tc_start=tcv, frames=start or None,
              size=os.path.getsize(out), chapters=chapters, made=db.now(), decoder=fam)
    return {"ok": True, "bytes": os.path.getsize(out), "frames": start}
