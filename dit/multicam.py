"""Multicam: several cameras on the same take, aligned to each other (and to the recorder), grouped as one multicam clip for the editor. The PluralEyes way (align cameras on their
shared scratch audio) with our stronger evidence kept first: a shared recorder link, then timecode, then the waveform, camera against camera.

Storage: NO new table. Three more `kind` values of the replicated `av_sync` table: `mc` (automatic result), `mc_manual` (a person's group, locked), `mc_release` (back to automatic).
A group is ONE row (its links_json carries every member, the recorder placements and a generation), keyed by the group's anchor (the recorder file linked to 2+ cameras, else the
earliest camera): a peer sees a regroup whole or not at all. Alone / candidates / not_placed clips have a row of their own. Old code that does not know these kinds ignores them.

Times are samples at 48000 on the group's own timeline, the earliest camera at 0. The group's frame rate is its anchor's; every start is converted from samples to frames there.
Nothing here edits a media file."""
from __future__ import annotations
import hashlib, json, logging, os, re, threading
from . import avsync, camalign, db, names, syncstatus, tc as tcm, audit

log = logging.getLogger("dit.multicam")
G_RATE = 48000
VERSION = 2                       # bump when the alignment method changes (invalidates cached pair results)
TC_ONLY_CAP = 0.45                # a timecode-only link the sound or the clip dates disagree with stays below avsync.MATCH_MIN (0.5): it is not grouped
MAX_PER_CLIP = 4                  # candidate partners per clip
MAX_PAIRS_PER_PROJECT = 20000     # hard cap of audio comparisons per sweep of a project (every clip against every clip of the other cameras: 200 clips are 20,000 pairs)
_pair_cache: dict = {}
_lock = threading.RLock()
_seen_fp: dict = {}
_sweep_lock = threading.Lock()


# ------------------------------------------------------------------------------------------------------------------------------ camera to camera alignment (M1)
def _windows(x, rate, n=4, w=10.0):
    """Up to n of the loudest non-overlapping w-second windows of the first minute of x: [(start sample, window)]."""
    np = avsync.np
    W = int(w * rate)
    if len(x) <= W:
        return [(0, x)]
    c2 = np.concatenate([[0.0], np.cumsum(x.astype(np.float64) ** 2)])
    e = c2[W:] - c2[:-W]
    out, taken = [], []
    for _ in range(n):
        if not len(e):
            break
        s = int(np.argmax(e))
        if e[s] <= 0:
            break
        out.append((s, x[s:s + W]))
        lo, hi = max(0, s - W // 2), s + W // 2
        e = e.copy()
        e[lo:hi] = 0
    return out


def _find(vx, px, vy, py, rate):
    """Find a loud stretch of camera X inside the head of camera Y. -> {y_at_x0 (sample of Y at X's first frame), conf, z} or None."""
    np = avsync.np
    hx = avsync.camera_audio(vx, px, rate, 0, 60.0)
    hy = avsync.camera_audio(vy, py, rate, 0, 180.0)
    if hx is None or hy is None or len(hx) < rate or len(hy) < rate:
        return None
    best = None
    envy = avsync._env(hy, rate)
    d = int(round(rate / avsync.COARSE_HZ))
    for st, win in _windows(hx, rate):
        if float(np.abs(win).max()) < 1e-4 or len(win) < 2 * rate:
            continue
        c = avsync._ncc(envy, avsync._env(win, rate))
        if c is None:
            continue
        k = int(np.argmax(c))
        z = avsync._z(c, k, guard=avsync.COARSE_HZ // 2)
        pad = int(0.2 * rate)
        s0 = max(0, k * d - pad)
        seg = hy[s0:s0 + len(win) + 2 * pad]
        if len(seg) < len(win):
            continue
        lag, zr = avsync._gcc(seg, win, rate)
        if lag is None:
            continue
        conf = min(avsync._conf(z), avsync._conf(zr)) if zr else avsync._conf(z)
        if best is None or conf > best["conf"]:
            best = {"y_at_x0": int(s0 + lag - st), "conf": conf, "z": round(z, 1)}
    return best


def cam_align(va, pa, vb, pb, rate=G_RATE):
    """Camera A against camera B by their scratch audio. -> {b_at_a0 (B's sample at A's first frame: positive = B started earlier), conf, z, rate} or None.
    Tries A's loud stretches inside B's head, then B's inside A's head (whichever camera started first holds the other's start)."""
    if not avsync.HAVE_NP:
        return None
    for v in (va, vb):
        if os.path.splitext(v["rel"])[1].lower() in avsync.NO_AUDIO_DECODE or not (v["m"].get("technical") or {}).get("audio"):
            return None
    # 2026-11-29: the same search as camera against recorder (dit/camalign.py): whole clip against whole clip at every shift, the evenly spaced stretches, the tie-break and the
    # 'ambiguous: check' state. (It used to look for a loud stretch of one clip in the first 180 s of the other, with a confidence that did not separate right from wrong.)
    ca, cb = camalign.audio_of(va, pa), camalign.audio_of(vb, pb)
    if ca is None or cb is None:
        return None
    r = camalign.align(va, ca, vb, cb)
    if not r or "b_at_a0" not in r:
        return None
    out = {"b_at_a0": r["b_at_a0"], "conf": r.get("conf", 0.0), "z": r.get("z"), "rate": G_RATE}
    for k in ("ambiguous", "ncc", "ratio", "agree", "n_win", "drift_frames", "drift_flag", "drift_ppm", "overlap_s"):
        if r.get(k) is not None:
            out[k] = r[k]
    return out


def recorder_derived(la, lb):
    """Both cameras link to the same sound file(s): the offset between them, no audio read. -> (d_samples at 48000 = start(B) - start(A), conf, note) or None.
    The camera whose first frame sits later on the file starts later: start(B) - start(A) = (a_at_v0(B) - a_at_v0(A)) / rate."""
    ia = {(l["ajob"], l["arel"]): l for l in la}
    best = None
    for l in lb:
        k = (l["ajob"], l["arel"])
        if k in ia and l.get("rate") == ia[k].get("rate"):
            conf = min(l.get("confidence", 0), ia[k].get("confidence", 0))
            d = int(round((l["a_at_v0"] - ia[k]["a_at_v0"]) / l["rate"] * G_RATE))
            if best is None or conf > best[1]:
                best = (d, conf, "both linked to %s" % l.get("aname"))
    return best


def _span(v):
    s, fps, d = avsync.video_tc(v)
    return s, fps, d


def _dates_apart(a, b, da, db_):
    """'5 hours' when both clips carry a creation date and the two recordings are more than an hour apart by those dates, else None. A camera with its clock unset is
    only judged on timecode-only links, where the waveform has not confirmed anything."""
    ma, mb = avsync._local_dt((a["m"].get("technical") or {}).get("date")), avsync._local_dt((b["m"].get("technical") or {}).get("date"))
    if not (ma and mb and da and db_):
        return None
    dt = (mb - ma).total_seconds()
    gap = max(-db_ - dt, dt - da, 0.0)                         # seconds between the end of one recording and the start of the other
    if gap > 3600:
        return "%.1f hours" % (gap / 3600.0)
    return None


def edge(a, b, la, lb, audio_ok=True, budget=None):
    """Evidence that cameras a and b shot the same time: {d (start(b) - start(a), samples at 48000), conf, method, notes, wave: ran|skipped|none, reason?} or None when there is no
    evidence at all. Strongest first: shared recorder link, timecode (checked against the waveform), waveform alone."""
    key = (a["m"].get("checksum", {}).get("value") or a["key"], a["rel"], b["m"].get("checksum", {}).get("value") or b["key"], b["rel"], VERSION, _tc_trusted())      # the file name too: two different files of one size written in the same second share an 'inplace:size:time' checksum
    with _lock:
        if key in _pair_cache and _pair_cache[key].get("wave") != "skipped":
            return _pair_cache[key]
    notes, res = [], None
    rd = recorder_derived(la, lb)
    if rd and rd[1] >= avsync.MATCH_MIN:
        res = {"d": rd[0], "conf": round(rd[1], 3), "method": "recorder", "notes": [rd[2] + " (no audio read)"], "wave": "none"}
    else:
        sa, fa, da = _span(a)
        sb, fb, db_ = _span(b)
        tcd, tcconf = None, 0.0
        if sa is not None and sb is not None and da and db_:
            diff = sb - sa
            if diff > 43200:
                diff -= 86400
            elif diff < -43200:
                diff += 86400
            lo, hi = max(0.0, diff), min(da, diff + db_)
            ov = hi - lo
            if ov >= 1.0 / (fa or 25):
                tcd = int(round(diff * G_RATE))
                tcconf = round(0.55 + 0.4 * min(1.0, ov / min(da, db_)), 3)
        wv, wave = None, "none"
        can = avsync.HAVE_NP and (a["m"].get("technical") or {}).get("audio") and (b["m"].get("technical") or {}).get("audio")
        if can:
            pa, pb = (avsync.media_path(*a["key"]) if audio_ok else None), (avsync.media_path(*b["key"]) if audio_ok else None)
            if not audio_ok:
                wave = "deferred"
            elif not (pa and pb):
                wave = "skipped"
            elif budget is not None and budget[0] <= 0:
                wave = "skipped"
            else:
                if budget is not None:
                    budget[0] -= 1
                try:
                    wv = cam_align(a, pa, b, pb)
                except Exception:
                    log.exception("camera to camera alignment")
                wave = "ran"
        wd = -wv["b_at_a0"] if wv else None                       # start(b) - start(a) from the waveform
        if wv and wv["conf"] >= avsync.MATCH_MIN:
            if tcd is not None and abs(tcd - wd) <= G_RATE / (fa or 25):
                res = {"d": wd, "conf": max(wv["conf"], 0.97), "method": "timecode+waveform", "notes": [], "wave": wave}
            else:
                res = {"d": wd, "conf": wv["conf"], "method": "waveform", "notes": (["timecode was off by %.2f s; the waveform won" % ((tcd - wd) / G_RATE)] if tcd is not None else []), "wave": wave}
        elif tcd is not None:
            res = {"d": tcd, "conf": tcconf, "method": "timecode", "notes": [], "wave": wave}
            why = None
            if wave == "ran" and wv is not None:                  # the sound had something to compare and found no match: it speaks against the timecode
                why = "the sound of the two clips did not match, so timecode alone is not enough to call them one take"
            elif wave == "ran" and _tc_trusted():                 # silent or too short to compare: no evidence either way, the timecode stands (as before)
                res["notes"].append("timecode not confirmed by the waveform (no usable sound)")
                res["conf"] = min(res["conf"], 0.7)
            elif not _tc_trusted():
                why = "timecode on this production restarts on every clip or roll, so it cannot show that the two clips were shot at the same moment"
            if why is None:
                gap = _dates_apart(a, b, da, db_)
                if gap:
                    why = "the clips were recorded %s apart by their own dates, so they cannot be one take" % gap
            if why:                                              # below MATCH_MIN: kept as a note on the clip, never grouped on its own
                res["notes"].append(why)
                res["conf"] = min(res["conf"], TC_ONLY_CAP)
                res["tc_only_rejected"] = True
        elif wv:
            res = {"d": wd, "conf": wv["conf"], "method": "waveform", "notes": ([wv["ambiguous"]] if wv.get("ambiguous") else []), "wave": wave, "weak": True}
        elif wave in ("skipped", "deferred"):
            res = {"d": None, "conf": 0.0, "method": None, "notes": [], "wave": wave}
    if res is None:
        return None
    if res.get("wave") != "skipped" and res.get("wave") != "deferred":
        with _lock:
            _pair_cache[key] = res
            if len(_pair_cache) > 4000:
                _pair_cache.pop(next(iter(_pair_cache)))
    return res


# ------------------------------------------------------------------------------------------------------------------------------ candidates
def _day_n(v):
    r = db.one("SELECT date FROM shoot_day WHERE id=?", (v["day_id"],))
    return r["date"] if r else None


def _same_window(a, b, dates):
    """Cheap test: could the two cameras have rolled at the same time? The shoot day (or the adjacent one, for night shoots) is the gate, never the clip's own date alone: a camera
    with its clock unset is not thrown out before its timecode or waveform is looked at."""
    if a["project_id"] != b["project_id"]:
        return False
    if a["day_id"] == b["day_id"]:
        return True
    da, db_ = dates.get(a["day_id"]), dates.get(b["day_id"])
    if da and db_:
        import datetime
        try:
            return abs((datetime.date.fromisoformat(da) - datetime.date.fromisoformat(db_)).days) <= 1
        except ValueError:
            return False
    return False


_EPOCH = None


def _facts(v):
    """Everything the cheap test needs from a clip, read once per sweep instead of once per pair."""
    import datetime
    global _EPOCH
    _EPOCH = _EPOCH or datetime.datetime(1970, 1, 1)
    s, fps, d = _span(v)
    t = v["m"].get("technical") or {}
    m = avsync._local_dt(t.get("date"))
    sl = avsync.video_slate(v["m"])
    sid = (avsync._norm_id(sl["scene"]), avsync._norm_id(sl["take"])) if sl["scene"] and sl["take"] else None
    return {"v": v, "lab": _cam_id(v), "s": s, "fps": fps, "d": d, "e": (m - _EPOCH).total_seconds() if m else None, "slate": sid, "audio": bool(t.get("audio")), "day": v["day_id"]}


def _tc_trusted():
    """Does timecode say anything about WHEN a camera rolled on this production? Only a jammed (free-run) timecode does. Record-run timecode starts again at 00:00:00:00 on every clip,
    hour-per-roll restarts per card, and `none` means there is none: two cameras then 'overlap' on timecode without having shot the same moment."""
    try:
        return str(db.get_setting("timecode_mode", "jammed") or "jammed") == "jammed"
    except Exception:
        return True


def _cheap_f(fa, fb, tc_trust=True):
    """Cheap evidence score that the two overlap in real time (0 = none): timecode span, the clip dates and lengths, a shared slate."""
    da, db_ = fa["d"], fb["d"]
    if fa["s"] is not None and fb["s"] is not None and da and db_:
        diff = fb["s"] - fa["s"]
        diff = diff - 86400 if diff > 43200 else (diff + 86400 if diff < -43200 else diff)
        if min(da, diff + db_) - max(0.0, diff) >= 1.0 / (fa["fps"] or 25):
            return 3 if tc_trust else 1                      # record-run timecode overlaps by accident: only a hint, the waveform decides
    if fa["e"] is not None and fb["e"] is not None and da and db_:
        if -db_ <= fb["e"] - fa["e"] <= da:
            return 2
    if fa["slate"] and fa["slate"] == fb["slate"]:
        return 2
    return 0


def _cheap(a, b):
    return _cheap_f(_facts(a), _facts(b))


def angle_of(v):
    return names.angle_of(v["m"], v.get("card"))           # a hand placement (user field `angle`) first, else the clip's original camera label


_SIDECAR_DIRS = {"proxies", "proxy", "dailies", "lrv", "thumbs", "thumbnails", "sidecar", "misc"}


_CORP = re.compile(r"[\s,]+(inc\.?|incorporated|corp\.?|corporation|co\.?,?\s*ltd\.?|ltd\.?|llc|gmbh|company)$", re.I)


def body_of(t):
    """(make, model, serial) of the camera BODY a clip's header names (`technical`: the make / model / body_serial the probe read, else the body_make / body_model / body_uuid of the BRAW,
    Resolve-proxy and maker-comment tags). Cleaned so the same body reads the same in a BRAW file and in its proxy: no 'Inc.' after the make, no make repeated in front of the model.
    The serial is the body's own serial number, else the camera's UUID (Blackmagic). Empty strings where the file says nothing."""
    make = str(t.get("make") or t.get("body_make") or "").strip()
    model = str(t.get("model") or t.get("body_model") or "").strip()
    ser = str(t.get("body_serial") or t.get("body_uuid") or "").strip()
    make = _CORP.sub("", make).strip()
    first = make.split(" ")[0].casefold() if make else ""
    parts = model.split(" ", 1)
    if first and len(parts) == 2 and parts[0].casefold() == first:
        model = parts[1].strip()
    model = re.sub(r"\s+\d+(\.\d+)?\s*mm$", "", model, flags=re.I)         # a phone's tag names the lens in use ("iPhone 16 Pro Max 24mm", 48mm, 13mm): one body, not three
    return make, model, ser


def camera_folder(v):
    """(folder name, first camera sub-folder) the clip came from. A file list dropped from a camera's own Proxies / dailies folder is that camera's: the folder is the one above."""
    card = v.get("card") or (v["m"].get("camera") or {}).get("label") or ""
    root = v.get("root") or ""
    if root and os.path.basename(root.rstrip("/")).casefold() in _SIDECAR_DIRS:
        card = os.path.basename(os.path.dirname(root.rstrip("/"))) or card
    sub = [p for p in os.path.dirname(v.get("rel") or "").split("/") if p and p.casefold() not in _SIDECAR_DIRS][:1]       # a camera folder inside a dropped folder; its Proxies / dailies folder is the same camera
    return card, "/".join(sub)


def _cam_id(v):
    """WHICH CAMERA a clip came from, for 'a camera cannot be on two clips at once' and 'compare with the other cameras': never the track a person (or a dropped file list) put it on (a file list
    dropped on one track must not turn five cameras into one) and never a reel letter on its own. In order of strength:
    - the same BODY: make + model + serial (or the camera's UUID) read from the header: one camera in whatever folder, two bodies of one model in one folder are two cameras;
    - make + model with no serial: the model in its camera folder (two phones of one model in two folders are two cameras; two different models never are one);
    - nothing in the header: its camera folder (the job's folder, plus the first sub-folder when a whole parent folder was dropped; Proxies / dailies belong to the camera)."""
    t = v["m"].get("technical") or {}
    make, model, ser = body_of(t)
    folder = "%s|%s" % camera_folder(v)
    if ser:
        return _norm_label("body|%s|%s|%s" % (make, model, ser))
    if make and model:
        return _norm_label("model|%s|%s|%s" % (make, model, folder))
    return _norm_label("folder|" + folder)


def camera_groups(vids):
    """{clip key: camera id} for the picture clips given: `_cam_id` of each, and a clip that is the SAME recording as another (a RAW file's proxy that lost its tags, a 360 take's second lens
    file) takes its leader's camera. This is the identity the sweep compares by, so a dropped file list shows one track per camera the way folders do."""
    ids = {v["key"]: _cam_id(v) for v in vids}
    twins = _lens_twins(vids)
    twins.update(_stem_twins(vids, set(twins)))
    for f, lead in twins.items():
        if lead in ids and f in ids:
            ids[f] = ids[lead]
    return ids


def _norm_label(s):
    return " ".join(str(s or "").split()).casefold()


def candidates(vids, dates):
    """{vkey: [(score, other)]} the top partners per clip: different angle, inside the shoot-day window, and cheap evidence of overlapping in time."""
    import bisect
    out = {}
    by_proj = {}
    for v in vids:
        by_proj.setdefault(v["project_id"], []).append(v)
    tc_trust = _tc_trusted()
    for lst in by_proj.values():
        facts = [_facts(v) for v in lst]
        days = sorted({f["day"] for f in facts}, key=str)
        near_days = {d: [x for x in days if x == d or _same_window({"project_id": 0, "day_id": d}, {"project_id": 0, "day_id": x}, dates)] for d in days}
        pools = {}                                               # per shoot day: the clips of that day and the adjacent ones, with an index for each kind of evidence (not every pair is looked at)

        def pool_of(d):
            if d not in pools:
                items = [f for f in facts if f["day"] in near_days[d]]
                tcs = sorted((f["s"], i) for i, f in enumerate(items) if f["s"] is not None and f["d"])
                ets = sorted((f["e"], i) for i, f in enumerate(items) if f["e"] is not None and f["d"])
                slates = {}
                for i, f in enumerate(items):
                    if f["slate"]:
                        slates.setdefault(f["slate"], []).append(i)
                pools[d] = {"items": items, "tc": tcs, "tc_max": max((f["d"] for f in items if f["s"] is not None and f["d"]), default=0), "e": ets,
                            "e_max": max((f["d"] for f in items if f["e"] is not None and f["d"]), default=0), "slate": slates,
                            "same_day_audio": [f for f in items if f["day"] == d and f["audio"]]}
            return pools[d]
        for fa in facts:
            a = fa["v"]
            pl = pool_of(fa["day"])
            items = pl["items"]
            hit = set()
            if fa["s"] is not None and fa["d"] and pl["tc"]:
                for j in (-86400, 0, 86400):                       # start(b) + j inside [start(a) - longest clip, start(a) + len(a)]: the same wrap-around the pair test uses
                    lo = bisect.bisect_left(pl["tc"], (fa["s"] - pl["tc_max"] - j, -1))
                    hi = bisect.bisect_right(pl["tc"], (fa["s"] + fa["d"] - j, 10 ** 9))
                    hit.update(i for _s, i in pl["tc"][lo:hi])
            if fa["e"] is not None and fa["d"] and pl["e"]:
                lo = bisect.bisect_left(pl["e"], (fa["e"] - pl["e_max"], -1))
                hi = bisect.bisect_right(pl["e"], (fa["e"] + fa["d"], 10 ** 9))
                hit.update(i for _s, i in pl["e"][lo:hi])
            if fa["slate"]:
                hit.update(pl["slate"].get(fa["slate"], ()))
            sc = []
            for i in sorted(hit):
                fb = items[i]
                if fb is fa or fb["lab"] == fa["lab"]:
                    continue
                c = _cheap_f(fa, fb, tc_trust)
                if c:
                    sc.append((c, fb["v"]))
            sc.sort(key=lambda t: (-t[0], t[1]["job_id"], t[1]["rel"]))
            sc = sc[:MAX_PER_CLIP]
            if fa["audio"]:                                       # camera against camera works on SOUND, like camera against recorder: every clip of every other camera that has audio is
                have = {x[1]["key"] for x in sc}                  # a candidate, whatever its date, timecode or shoot day (the clocks of cameras are often wrong, and a clock is not evidence of sound)
                sc += sorted(((1, fb["v"]) for fb in facts if fb is not fa and fb["audio"] and fb["lab"] != fa["lab"] and fb["v"]["key"] not in have),
                             key=lambda t: (t[1]["job_id"], t[1]["rel"]))
            out[a["key"]] = sc
    return out


# ------------------------------------------------------------------------------------------------------------------------------ the group builder (M2)
def gid_of(anchor_key):
    return "m" + hashlib.sha1(("%s|%s" % tuple(anchor_key)).encode()).hexdigest()[:8]


def _find_root(p, x):
    while p[x] != x:
        p[x] = p[p[x]]
        x = p[x]
    return x


OVERLAP_TOL_S = 1.0               # two clips of ONE camera cannot be on the timeline at the same time: an edge that would put them more than this on top of each other is refused


def _camera_overlap(posa, posb, nodes, shift):
    """Do two components, the second moved by `shift` samples, put two clips of ONE camera on top of each other? -> (keyA, keyB, seconds) of the worst or None."""
    worst = None
    tol = OVERLAP_TOL_S * G_RATE
    for ka, pa in posa.items():
        la = _cam_id(nodes[ka])
        da = float((nodes[ka]["m"].get("technical") or {}).get("duration") or 0) * G_RATE
        for kb, pb in posb.items():
            if _cam_id(nodes[kb]) != la:
                continue
            pb2 = pb + shift
            db_ = float((nodes[kb]["m"].get("technical") or {}).get("duration") or 0) * G_RATE
            ov = min(pa + da, pb2 + db_) - max(pa, pb2)
            if ov > tol and (worst is None or ov > worst[2] * G_RATE):
                worst = (ka, kb, ov / G_RATE)
    return worst


def build_groups(vids, edges, links_of, fps_of=None, no_overlap=False, refused_out=None):
    """vids: video clip dicts; edges: {(ka, kb): edge dict with d = start(kb) - start(ka)}; links_of: {vkey: [recorder links]}.
    -> (groups, leftovers). A group = {members: {vkey: start_samples}, tree_edges, dropped, notes, anchor}.
    no_overlap (the automatic grouping): an edge that would put two clips of one camera on top of each other is refused (the more certain edges were taken first), and said so."""
    nodes = {v["key"]: v for v in vids}
    cand = [(e["conf"], ka, kb, e) for (ka, kb), e in edges.items() if e and e.get("d") is not None and e["conf"] >= avsync.MATCH_MIN and ka in nodes and kb in nodes]
    cand.sort(key=lambda t: (-t[0], t[1], t[2]))
    parent = {k: k for k in nodes}
    cpos = {k: {k: 0} for k in nodes}                              # per component root: member -> start (samples) on the component's own timeline
    tree, rest, refused = [], [], []
    for conf, ka, kb, e in cand:
        ra, rb = _find_root(parent, ka), _find_root(parent, kb)
        if ra != rb:
            shift = cpos[rb][kb] - e["d"] - cpos[ra][ka]           # ra's members move by this to sit where the edge says (start(kb) - start(ka) = d)
            if no_overlap:
                bad = _camera_overlap(cpos[rb], cpos[ra], nodes, shift)
                if bad:
                    refused.append((ka, kb, e, bad))
                    continue
            parent[ra] = rb
            for k, p in cpos.pop(ra).items():                       # ra's members join rb's timeline
                cpos[rb][k] = p + shift
            tree.append((ka, kb, e))
        else:
            rest.append((ka, kb, e))
    comps = {}
    for k in nodes:
        comps.setdefault(_find_root(parent, k), []).append(k)
    groups = []
    for members in comps.values():
        if len(members) < 2:
            continue
        adj = {k: [] for k in members}
        for ka, kb, e in tree:
            if ka in adj and kb in adj:
                adj[ka].append((kb, e["d"], e))
                adj[kb].append((ka, -e["d"], e))
        root = min(members)
        pos, order, stack = {root: 0}, [root], [root]
        while stack:
            x = stack.pop()
            for y, d, _e in sorted(adj[x], key=lambda t: t[0]):
                if y not in pos:
                    pos[y] = pos[x] + d
                    order.append(y)
                    stack.append(y)
        lo = min(pos.values())
        pos = {k: p - lo for k, p in pos.items()}
        dropped, notes = [], {k: [] for k in members}
        for ka, kb, e in rest:
            if ka in pos and kb in pos:
                pred = pos[kb] - pos[ka]
                fps = (fps_of or {}).get(ka) or 25
                if abs(pred - e["d"]) > G_RATE / fps:
                    dropped.append((ka, kb, e))
                    msg = "%s and %s disagree by %.2f s through the other cameras" % (angle_of(nodes[ka]), angle_of(nodes[kb]), abs(pred - e["d"]) / G_RATE)
                    notes[ka].append(msg); notes[kb].append(msg)
        groups.append({"members": pos, "tree": tree, "notes": notes, "dropped": dropped, "edges": {k: [] for k in members}})
    for ka, kb, e, bad in refused:
        msg = "%s and %s fit by sound, but that would put %s and %s of one camera %.0f s on top of each other, so they are not placed together" % (
            os.path.basename(ka[1]), os.path.basename(kb[1]), os.path.basename(bad[0][1]), os.path.basename(bad[1][1]), bad[2])
        for g in groups:
            for k in (ka, kb):
                if k in g["notes"]:
                    g["notes"][k].append(msg)
        if refused_out is not None:
            refused_out.append((ka, kb, msg))
    in_group = {k for g in groups for k in g["members"]}
    return groups, [k for k in nodes if k not in in_group]


def anchor_of(members, links_of, nodes):
    """The recorder file linked to the most cameras of the group (two or more), else the earliest camera. -> {kind, key:[job, rel], name}"""
    cnt = {}
    for k in members:
        for l in links_of.get(k, []):
            c = cnt.setdefault((l["ajob"], l["arel"]), [0, 0.0, l.get("aname")])
            c[0] += 1
            c[1] += l.get("confidence", 0)
    rec = [(n, s, key, nm) for key, (n, s, nm) in cnt.items() if n >= 2]
    if rec:
        n, s, key, nm = sorted(rec, key=lambda t: (-t[0], -t[1], t[2]))[0]
        return {"kind": "recorder", "key": list(key), "name": nm}
    first = min(members, key=lambda k: (members[k], k))
    return {"kind": "camera", "key": list(first), "name": os.path.basename(first[1])}


def _sound_placement(members, links_of, fps_of):
    """The recorder files on the group's timeline: each once, at the offset of the most confident camera that links it; the lane per recorder. -> (list, notes)"""
    best, notes = {}, []
    for k, start in members.items():
        for l in links_of.get(k, []):
            fk = (l["ajob"], l["arel"])
            at = int(start - round(l["a_at_v0"] * G_RATE / l["rate"]))
            cur = best.get(fk)
            if cur is None or l.get("confidence", 0) > cur["confidence"]:
                if cur is not None and abs(cur["at_samples"] - at) > G_RATE / (fps_of.get(k) or 25):
                    notes.append("%s: cameras disagree by %.2f s where it sits; the more certain one was used" % (l.get("aname"), abs(cur["at_samples"] - at) / G_RATE))
                best[fk] = {"ajob": l["ajob"], "arel": l["arel"], "name": l.get("aname"), "at_samples": at, "rate": l["rate"], "confidence": l.get("confidence", 0), "recorder": l.get("recorder"),
                            "fam": l.get("fam"), "fam_idx": l.get("fam_idx", 0), "method": l.get("method")}
            elif abs(cur["at_samples"] - at) > G_RATE / (fps_of.get(k) or 25):
                notes.append("%s: cameras disagree by %.2f s where it sits; the more certain one was used" % (l.get("aname"), abs(cur["at_samples"] - at) / G_RATE))
    recs = sorted({s["recorder"] for s in best.values() if s["recorder"]})
    for s in best.values():
        s["lane"] = recs.index(s["recorder"]) + 1 if s["recorder"] in recs else 1
    return sorted(best.values(), key=lambda s: (s["lane"], s["at_samples"], s.get("fam_idx", 0), s["name"] or "")), sorted(set(notes))


# ------------------------------------------------------------------------------------------------------------------------------ store
def _put(kind, vkey, state, payload, sig="", note="", pending=0):
    return avsync.put(kind, vkey, state, payload, [], "", note, pending)       # no fingerprint on the row: an identical result is never written twice, whatever else moved in the project


def effective(project_id=None):
    """{row key: {state, locked, data, pending, created, kind}}: the newest manual / release row, else the newest non-pending `mc` row (a result made without the media never replaces
    one made with it), else the newest `mc` row. state 'dissolved' rows are dropped."""
    rows = db.q("SELECT * FROM av_sync WHERE kind IN ('mc','mc_manual','mc_release') ORDER BY created DESC, id DESC")
    mine = {j["id"] for j in db.q("SELECT id FROM job WHERE project_id=?", (int(project_id),))} if project_id is not None else None      # a session sees only its own groups
    ctl, newest, good = {}, {}, {}
    for r in rows:
        if mine is not None and r["vjob"] not in mine:
            continue
        k = (r["vjob"], r["vrel"])
        if r["kind"] in ("mc_manual", "mc_release"):
            ctl.setdefault(k, r)
        else:
            newest.setdefault(k, r)
            if not r["pending"]:
                good.setdefault(k, r)
    out = {}
    for k in set(ctl) | set(newest):
        c = ctl.get(k)
        if c is not None and c["kind"] == "mc_manual":
            r, locked = c, True
        else:
            r, locked = good.get(k) or newest.get(k), False
            if r is None:
                continue
        try:
            data = json.loads(r["links_json"])
        except ValueError:
            continue
        if r["state"] == "dissolved":
            continue
        out[k] = {"state": r["state"], "locked": locked, "data": data, "pending": bool(r["pending"]), "created": r["created"], "note": r["note"], "sig": r["sig"],
                  "newest": {"sig": (newest.get(k) or {}).get("sig"), "pending": bool((newest.get(k) or {}).get("pending")), "note": (newest.get(k) or {}).get("note")}}
    return out


def index(project_id=None):
    """-> ({gid: group}, {vkey: gid}, {vkey: single-clip info}). Locked groups win when a clip is in two."""
    eff = effective(project_id)
    groups, member_of, singles = {}, {}, {}
    for k, e in sorted(eff.items(), key=lambda kv: (not kv[1]["locked"], kv[0])):
        d = e["data"]
        if e["state"] == "grouped":
            gid = d["gid"]
            if gid in groups:
                continue
            groups[gid] = {**d, "row": list(k), "locked": e["locked"], "pending": e["pending"], "created": e["created"]}
            for m in d["members"]:
                member_of[(m["vjob"], m["vrel"])] = gid
        else:
            singles[k] = {"state": e["state"], "locked": e["locked"], "reason": d.get("reason"), "edges": d.get("edges", []), "pending": e["pending"]}
    for k in list(singles):
        if k in member_of:
            singles.pop(k)
    return groups, member_of, singles


def counts(project_id, job_id=None):
    groups, member_of, singles = index(project_id)
    keys = None
    if job_id is not None:
        keys = {k for k in list(member_of) + list(singles) if k[0] == job_id}
    g = {gid for k, gid in member_of.items() if keys is None or k in keys}
    return {"groups": len(g), "angles": len([k for k in member_of if keys is None or k in keys]), "not_placed": len([1 for k, s in singles.items() if s["state"] == "not_placed" and (keys is None or k in keys)])}


# ------------------------------------------------------------------------------------------------------------------------------ sweep
def _not_placed_reason(v, best_conf, wave, others_exist):
    t = v["m"].get("technical") or {}
    ext = os.path.splitext(v["rel"])[1].lower()
    if wave in ("skipped", "deferred"):
        return "waiting for the other Mac's media" if wave == "skipped" else "sync still running"
    if ext in avsync.NO_AUDIO_DECODE and not t.get("timecode"):
        return "RAW with no audio decode here and no timecode"
    if not t.get("audio") and not t.get("timecode"):
        return "no timecode and no audio"
    if not t.get("audio"):
        return "no camera audio, and its timecode overlaps nothing"
    if best_conf >= avsync.CAND_MIN:
        return "weak match (best %.2f, needs %.2f)" % (best_conf, avsync.MATCH_MIN)
    return "no other camera overlaps it"


def sweep(project_id=None, audio_ok=True, force=False, clips=None):
    """Re-group every project (or one) whose evidence changed. -> number of rows written. `clips` is a load_clips() result the caller already holds."""
    if not db.get_setting("sync_sound", True) or not db.get_setting("sync_multicam", True):
        return 0
    clips = avsync.load_clips(project_id) if clips is None else clips
    wrote = 0
    with _sweep_lock:                                               # one camera-to-camera sweep at a time (the worker and the Sync button must not both read every clip)
        for pid in sorted({c["project_id"] for c in clips}):
            wrote += _sweep_project(pid, [c for c in clips if c["project_id"] == pid], audio_ok, force)
    return wrote


def _lens_twins(vids):
    """{(job, rel) of a second lens file: (job, rel) of the first} for the takes dit/takes.py calls 'lens files' (Insta360 _00_ / _10_: one recording, two lenses, the same sound)."""
    from . import takes
    out, by_job = {}, {}
    for v in vids:
        by_job.setdefault(v["job_id"], []).append(v)
    for jid, lst in by_job.items():
        try:
            tks = takes.group([{"rel": v["rel"], "size": v["m"].get("size") or 0, "tech": v["m"].get("technical") or {}} for v in lst])
        except Exception:
            continue
        for tk in tks:
            if tk.get("kind") == "lens files" and len(tk["members"]) > 1:
                for m in tk["members"][1:]:
                    out[(jid, m)] = (jid, tk["members"][0])
    return out


def _stem_twins(vids, taken):
    """{follower: leader} for the SAME recording held twice (a RAW file and its proxy / dailies: same name stem, same length to a frame, different file): the biggest file leads, the other is placed
    with it and never compared. Asked the same way for a dropped file list and for dropped folders, so both give the same placement."""
    import collections
    by = collections.defaultdict(list)
    for v in vids:
        if v["key"] in taken:
            continue
        d = (v["m"].get("technical") or {}).get("duration")
        if d:
            by[(os.path.splitext(os.path.basename(v["rel"]))[0].casefold(), round(float(d) * 25))].append(v)
    out = {}
    for lst in by.values():
        if len(lst) > 1 and len({os.path.splitext(v["rel"])[1].lower() for v in lst}) > 1:
            lead = max(lst, key=lambda v: (v["m"].get("size") or 0, v["rel"]))
            for v in lst:
                if v is not lead:
                    out[v["key"]] = lead["key"]
    return out


def _locked_keys(project_id):
    """Clips that belong to a person's group or were set alone by hand: the automatic grouping leaves them out."""
    eff = effective(project_id)
    keys = set()
    for k, e in eff.items():
        if not e["locked"]:
            continue
        if e["state"] == "grouped":
            keys |= {(m["vjob"], m["vrel"]) for m in e["data"]["members"]}
        else:
            keys.add(k)
    return keys


def _sweep_project(pid, clips, audio_ok, force=False):
    vids_all = [c for c in clips if c["kind"] == "video"]
    if len(vids_all) < 2:
        return 0
    eff_av = avsync.effective_cached()
    locked = _locked_keys(pid)
    vids = []
    for v in vids_all:
        if v["key"] in locked:
            continue
        ex = syncstatus.explained_video(v, None)
        if ex and ex[0] in ("mos", "highspeed"):
            continue                                              # no sync expected: out of the automatic grouping (a person can still add it)
        vids.append(v)
    links_of = {v["key"]: [l for l in (eff_av.get(v["key"]) or {}).get("links", [])] for v in vids}
    fp = hashlib.sha1(json.dumps([[v["key"], (v["m"].get("technical") or {}).get("timecode"), (v["m"].get("technical") or {}).get("date"), (v["m"].get("technical") or {}).get("duration"),
                                   avsync.user_val(v["m"], "tc"), (v["m"].get("checksum") or {}).get("value"), [(l["ajob"], l["arel"], l["a_at_v0"]) for l in links_of[v["key"]]],
                                   avsync.video_slate(v["m"]), angle_of(v)] for v in vids] + [sorted(locked), audio_ok, _tc_trusted()], default=str, sort_keys=True).encode()).hexdigest()
    # the media being on this Mac is part of the fingerprint only for clips that need the waveform (so a skipped result is re-made when the file turns up)
    fp2 = hashlib.sha1((fp + json.dumps([bool(avsync.media_path(*v["key"])) for v in vids if (v["m"].get("technical") or {}).get("audio")])).encode()).hexdigest()[:16]
    with _lock:
        if not force and _seen_fp.get(pid) == fp2:
            return 0
    dates = {r["id"]: r["date"] for r in db.q("SELECT id,date FROM shoot_day WHERE project_id=?", (pid,))}
    twins = _lens_twins(vids)
    twins.update(_stem_twins(vids, set(twins)))                     # a RAW file and its proxy are one recording too
    # the second lens file of a 360 take (Insta360 _00_ / _10_) is the same recording: it follows its leader and is never compared on its own
    nodes = {v["key"]: v for v in vids}
    prim = [v for v in vids if v["key"] not in twins]
    cand = candidates(prim, dates)
    edges, best_conf, wave_state = {}, {}, {}
    budget = [MAX_PAIRS_PER_PROJECT]
    if audio_ok and avsync.HAVE_NP:
        try:                                                        # every clip's audio is read ONCE (a few at a time), then all the pairs are compared from memory
            camalign.prefetch([(v, avsync.media_path(*v["key"])) for v in prim if (v["m"].get("technical") or {}).get("audio") and os.path.splitext(v["rel"])[1].lower() not in avsync.NO_AUDIO_DECODE
                               and avsync.media_path(*v["key"]) and len(cand.get(v["key"], [])) > 0])
        except Exception:
            log.exception("camera audio read")
    for ka, lst in sorted(cand.items()):
        for _s, b in lst:
            kk = tuple(sorted((ka, b["key"])))
            if kk in edges:
                continue
            a, bb = nodes[kk[0]], nodes[kk[1]]
            e = edge(a, bb, links_of.get(a["key"], []), links_of.get(bb["key"], []), audio_ok, budget)
            edges[kk] = e
            if e:
                for k in kk:
                    best_conf[k] = max(best_conf.get(k, 0), e["conf"])
                    if e.get("wave") in ("skipped", "deferred"):
                        wave_state[k] = e["wave"]
    fps_of = {k: float((v["m"].get("technical") or {}).get("fps") or 25) for k, v in nodes.items()}
    refused: list = []
    groups, left = build_groups(prim, {k: e for k, e in edges.items() if e}, links_of, fps_of, no_overlap=True, refused_out=refused)
    refused_msg = {}
    for ka, kb, msg in refused:
        refused_msg.setdefault(ka, msg)
        refused_msg.setdefault(kb, msg)
    for g in groups:                                                # a lens file of a take sits where its leader sits
        for fk, lk in twins.items():
            if lk in g["members"]:
                g["members"][fk] = g["members"][lk]
                g["notes"][fk] = ["the same recording as %s (its other lens file or its proxy): placed with it" % os.path.basename(lk[1])]
    left = list(left) + [fk for fk, lk in twins.items() if lk in left]
    wrote = 0
    prev_eff = effective(pid)
    now_rows = set()
    book = names.Book(pid)
    dayn = {}
    for g in groups:
        mem = g["members"]
        anchor = anchor_of(mem, links_of, nodes)
        gid = gid_of(anchor["key"])
        sound, snotes = _sound_placement(mem, links_of, fps_of)
        first = min(mem, key=lambda k: (mem[k], k))
        fps = fps_of[first]
        row_key = tuple(anchor["key"])
        now_rows.add(row_key)
        pend = any(wave_state.get(k) for k in mem)
        recs = {}
        for ka, kb, e in g["tree"]:
            recs.setdefault(ka, []).append({"with": list(kb), "samples": e["d"], "method": e["method"], "conf": e["conf"], "wave": e.get("wave")})
            recs.setdefault(kb, []).append({"with": list(ka), "samples": -e["d"], "method": e["method"], "conf": e["conf"], "wave": e.get("wave")})
        mlist = []
        for k in sorted(mem, key=lambda k: (mem[k], k)):
            v = nodes[k]
            t = v["m"].get("technical") or {}
            ed = recs.get(k, [])
            conf = min([x["conf"] for x in ed] or [1.0])
            nt = list(g["notes"].get(k, []))
            mlist.append({"vjob": k[0], "vrel": k[1], "name": os.path.splitext(v["name"])[0], "angle_default": angle_of(v), "start_samples": int(mem[k]), "rate": G_RATE,
                          "dur_s": float(t.get("duration") or 0), "fps": fps_of[k], "confidence": round(conf, 3), "method": (ed[0]["method"] if ed else "anchor"), "edges": ed, "notes": nt,
                          "drift_frames": None, "drift_flag": False})
        day = nodes[first]["day_id"]
        sl = avsync.video_slate(nodes[first]["m"])
        dayn.setdefault(day, []).append(gid)
        default_name = ("Sc %s Tk %s" % (sl["scene"], sl["take"])) if sl["scene"] and sl["take"] else "G%s-%d" % (day, len(dayn[day]))
        content = {"gid": gid, "name_default": default_name, "day_id": day, "anchor": anchor, "fps": fps, "members": mlist, "sound": sound, "notes": snotes,
                   "span_s": round(max(m["start_samples"] / G_RATE + m["dur_s"] for m in mlist), 3), "dropped": [[list(a), list(b)] for a, b, _e in g["dropped"]]}
        old = prev_eff.get(row_key)
        gen = 1
        if old and old["state"] == "grouped":
            og = {k: v for k, v in old["data"].items() if k != "gen"}
            gen = old["data"].get("gen", 1) if og == content else old["data"].get("gen", 1) + 1
        payload = {**content, "gen": gen}
        res = _put("mc", row_key, "grouped", payload, sig=fp2, note=avsync.wave_note("skipped(the other Mac's media)" if pend and any(wave_state.get(k) == "skipped" for k in mem) else ("deferred" if pend else None)), pending=pend)
        wrote += 1 if res else 0
    for k in left:
        v = nodes[k]
        if k in [tuple(r) for r in now_rows]:
            continue
        others = [x for x in vids if x["key"] != k and _cam_id(x) != _cam_id(v)]
        t = v["m"].get("technical") or {}
        had_cand = bool(cand.get(k)) and any(edges.get(tuple(sorted((k, b["key"])))) for _s, b in cand.get(k, []))
        weak = best_conf.get(k, 0)
        no_proof = (not t.get("audio") and not t.get("timecode"))
        compared = [b for _s, b in cand.get(k, []) if edges.get(tuple(sorted((k, b["key"])))) is not None and (edges[tuple(sorted((k, b["key"])))] or {}).get("wave") == "ran"]
        amb = next((n for kk, e in edges.items() if e and k in kk for n in (e.get("notes") or []) if str(n).startswith("ambiguous")), None)
        if k in refused_msg:
            state, reason = "not_placed", refused_msg[k]
        elif amb:
            state, reason = "not_placed", amb
        elif wave_state.get(k):
            state, reason = "not_placed", _not_placed_reason(v, weak, wave_state[k], bool(others))
        elif had_cand and weak >= avsync.CAND_MIN:
            state, reason = "not_placed", _not_placed_reason(v, weak, None, True)
        elif no_proof and others:
            state, reason = "not_placed", _not_placed_reason(v, weak, None, True)
        elif k in twins:
            state, reason = "not_placed", "the same recording as %s (its other lens file or its proxy), which is not placed" % os.path.basename(twins[k][1])
        elif compared:
            state, reason = "not_placed", "its sound was compared with %d clip%s of the other cameras and fits none of them" % (len(compared), "" if len(compared) == 1 else "s")
        elif others:                                                    # EVERY clip that is not placed says why
            dur = float(t.get("duration") or 0)
            if t.get("audio") and dur and dur < avsync.MIN_WINDOW_S:
                reason = "too short to compare by sound (%.1f s, it needs at least %d s)" % (dur, avsync.MIN_WINDOW_S)
            elif t.get("audio"):
                reason = "its sound could not be compared (silent, or no other camera has sound to compare with)"
            else:
                reason = _not_placed_reason(v, weak, None, True)
            state = "not_placed"
        else:
            state, reason = "alone", "no other camera in this session to compare it with"
        now_rows.add(k)
        res = _put("mc", k, state, {"reason": reason, "edges": [], "best": round(weak, 3)}, sig=fp2, note=avsync.wave_note("skipped(the other Mac's media)" if wave_state.get(k) == "skipped" else ("deferred" if wave_state.get(k) else None)), pending=1 if wave_state.get(k) else 0)
        wrote += 1 if res else 0
    for k, e in prev_eff.items():                                  # an automatic row that no longer describes anything (a group that became another, a clip now in a group): dissolved
        if not e["locked"] and k not in now_rows and e["state"] in ("grouped", "alone", "candidates", "not_placed") and (k[0] in {c["job_id"] for c in clips}):
            if _put("mc", k, "dissolved", {}, sig=fp2):
                wrote += 1
    with _lock:
        _seen_fp[pid] = fp2
    return wrote


# ------------------------------------------------------------------------------------------------------------------------------ read API (names applied)
def groups_payload(project_id, day_id=None):
    """GET /api/mc/groups: groups with angles named, sound lanes with channel names, and the not-placed list with reasons."""
    groups, member_of, singles = index(project_id)
    book = names.Book(project_id)
    clips = {c["key"]: c for c in avsync.load_clips(project_id)}
    out = []
    for gid, g in sorted(groups.items(), key=lambda kv: (kv[1]["day_id"] or 0, kv[1]["members"][0]["start_samples"] if kv[1]["members"] else 0, kv[0])):
        if day_id is not None and g.get("day_id") != day_id:
            continue
        angles = []
        for m in g["members"]:
            v = clips.get((m["vjob"], m["vrel"]))
            label = (v["m"].get("camera") or {}).get("label") if v else None
            nm = names.angle(book, project_id, m["angle_default"])
            angles.append({"angle": nm, "angle_default": m["angle_default"], "camera": label or m["angle_default"], "vjob": m["vjob"], "vrel": m["vrel"], "name": m["name"], "start_samples": m["start_samples"],
                           "start_frames": int(round(m["start_samples"] / G_RATE * g["fps"])), "dur_s": m["dur_s"], "confidence": m["confidence"], "method": m["method"], "drift_frames": m.get("drift_frames"),
                           "drift_flag": m.get("drift_flag", False), "locked": g["locked"], "notes": m.get("notes", [])})
        lanes = {}
        for s in g["sound"]:
            a = clips.get((s["ajob"], s["arel"]))
            chans = ([{"ch": c["ch"], "name": c["name"], "default": c["default"], "on": names.channel_on(book, a, c["ch"])} for c in names.channel_names(book, a)] if a else [])
            ln = lanes.setdefault(s["lane"], {"lane": s["lane"], "recorder": s["recorder"], "name": names.recorder_label(book, s["recorder"], s["recorder"] or "Recorder"), "files": [], "channels": chans})
            ln["files"].append({"ajob": s["ajob"], "arel": s["arel"], "name": s["name"], "at_samples": s["at_samples"], "seg": [max(0, -s["at_samples"]) / G_RATE, g["span_s"]]})
        out.append({"gid": gid, "name": names.group_name(book, gid, g["name_default"]), "day_id": g.get("day_id"), "state": "grouped", "anchor": g["anchor"], "angles": angles,
                    "sound": [lanes[k] for k in sorted(lanes)], "span_s": g["span_s"], "locked": g["locked"], "gen": g.get("gen", 1), "fps": g["fps"], "notes": g.get("notes", []),
                    "waiting": bool(g.get("pending"))})
    np_ = []
    for k, s in sorted(singles.items()):
        if s["state"] != "not_placed":
            continue
        v = clips.get(k)
        if not v or (day_id is not None and v["day_id"] != day_id):
            continue
        np_.append({"vjob": k[0], "vrel": k[1], "name": v["name"], "angle": names.angle(book, project_id, angle_of(v)), "reason": s["reason"]})
    return {"groups": out, "not_placed": np_, "names_version": book.max_id()}


def state_of(job_id, rel):
    pid = (db.one("SELECT project_id FROM job WHERE id=?", (int(job_id),)) or {}).get("project_id")
    groups, member_of, singles = index(pid)
    k = (int(job_id), rel)
    gid = member_of.get(k)
    if gid:
        return {"gid": gid, "state": "grouped", "group": next((g for g in groups_payload(pid)["groups"] if g["gid"] == gid), None)}
    s = singles.get(k)
    return {"gid": None, "state": (s or {}).get("state", "alone"), "reason": (s or {}).get("reason"), "group": None}


# ------------------------------------------------------------------------------------------------------------------------------ manual control (M3)
def _check_member(vjob, vrel):
    avsync._rel_ok(vrel)
    c = avsync._clip(int(vjob), vrel)
    if c["kind"] != "video":
        raise ValueError("%s is not a video clip" % vrel)
    return c


def _write_manual(row_key, group, who, via):
    avsync.put("mc_manual", tuple(row_key), "grouped", group, [], sig="manual", note="manual", pending=0)
    avsync.audit_write("mc_manual", who, via, row=list(row_key), gid=group.get("gid"), members=len(group.get("members", [])))
    avsync.kick()


def regroup(members, anchor=None, name=None, who="owner", via="page"):
    """A person says these clips are one multicam group. Offsets come from the evidence (recorder, timecode, waveform) where there is any; a clip with none is put at the start with a
    note so it can be nudged. The group is locked against the automatic grouping until released."""
    members = [(int(m["vjob"]), m["vrel"]) for m in (members or [])]
    if len(members) < 2 or len(members) > 16:
        raise ValueError("Pick between 2 and 16 clips to group")
    if len(set(members)) != len(members):
        raise ValueError("The same clip is in the list twice")
    vs = [_check_member(*m) for m in members]
    if len({v["project_id"] for v in vs}) != 1:
        raise ValueError("The clips must all belong to one project")
    pid = vs[0]["project_id"]
    eff_av = avsync.effective_all()
    links_of = {v["key"]: (eff_av.get(v["key"]) or {"links": []})["links"] for v in vs}
    edges = {}
    for i, a in enumerate(vs):
        for b in vs[i + 1:]:
            kk = tuple(sorted((a["key"], b["key"])))
            e = edge(*(a, b) if kk[0] == a["key"] else (b, a), links_of[kk[0]], links_of[kk[1]], True, None)
            if e and e.get("d") is not None and (e["conf"] >= avsync.MATCH_MIN or e.get("method") in ("recorder", "timecode")):
                edges[kk] = {**e, "conf": max(e["conf"], avsync.MATCH_MIN)}          # a person has decided: timecode or a shared recorder is enough to place it; a weak waveform peak is not
    fps_of = {v["key"]: float((v["m"].get("technical") or {}).get("fps") or 25) for v in vs}
    groups, left = build_groups(vs, edges, links_of, fps_of)
    pos = {}
    for g in groups:
        base = min(g["members"].values())
        for k, p in g["members"].items():
            pos[k] = p
    notes = {k: [] for k in members}
    for k in members:
        if k not in pos:
            pos[k] = 0
            notes[k].append("No offset could be found for this clip. It is set to the start of the group: nudge it.")
    lo = min(pos.values())
    pos = {k: p - lo for k, p in pos.items()}
    nodes = {v["key"]: v for v in vs}
    return _store_group(pid, nodes, pos, notes, links_of, fps_of, anchor, name, who, via, edges)


def _store_group(pid, nodes, pos, notes, links_of, fps_of, anchor, name, who, via, edges=None, gen_from=None):
    anc = None
    if anchor:
        if "vjob" in anchor:
            _check_member(anchor["vjob"], anchor["vrel"])
            anc = {"kind": "camera", "key": [int(anchor["vjob"]), anchor["vrel"]], "name": os.path.basename(anchor["vrel"])}
        else:
            a = avsync._clip(int(anchor["ajob"]), anchor["arel"])
            if a["kind"] != "sound":
                raise ValueError("the anchor must be a video clip or a sound file")
            anc = {"kind": "recorder", "key": [int(anchor["ajob"]), anchor["arel"]], "name": a["name"]}
    anc = anc or anchor_of(pos, links_of, nodes)
    gid = gid_of(anc["key"])
    sound, snotes = _sound_placement(pos, links_of, fps_of)
    first = min(pos, key=lambda k: (pos[k], k))
    fps = fps_of[first]
    mlist = []
    for k in sorted(pos, key=lambda k: (pos[k], k)):
        v = nodes[k]
        t = v["m"].get("technical") or {}
        ed = []
        for (ka, kb), e in (edges or {}).items():
            if k in (ka, kb) and e.get("d") is not None:
                ed.append({"with": list(kb if k == ka else ka), "samples": e["d"] if k == ka else -e["d"], "method": e["method"], "conf": e["conf"], "wave": e.get("wave")})
        mlist.append({"vjob": k[0], "vrel": k[1], "name": os.path.splitext(v["name"])[0], "angle_default": angle_of(v), "start_samples": int(pos[k]), "rate": G_RATE, "dur_s": float(t.get("duration") or 0),
                      "fps": fps_of[k], "confidence": 1.0, "method": "manual", "edges": ed, "notes": notes.get(k, []), "drift_frames": None, "drift_flag": False})
    day = nodes[first]["day_id"]
    sl = avsync.video_slate(nodes[first]["m"])
    content = {"gid": gid, "name_default": ("Sc %s Tk %s" % (sl["scene"], sl["take"])) if sl["scene"] and sl["take"] else "G%s" % gid[1:5], "day_id": day, "anchor": anc, "fps": fps, "members": mlist,
               "sound": sound, "notes": snotes, "span_s": round(max(m["start_samples"] / G_RATE + m["dur_s"] for m in mlist), 3), "dropped": []}
    prev = effective(pid).get(tuple(anc["key"]))
    gen = (prev["data"].get("gen", 1) + 1) if prev and prev["state"] == "grouped" else 1
    group = {**content, "gen": gen}
    _write_manual(anc["key"], group, who, via)
    if name:
        names.set_name(pid, "group", gid, 0, name, who=who, via=via)
    sweep(pid, True, True)                                         # clips now in a locked group leave their automatic group at once
    return {"ok": True, "group": next((g for g in groups_payload(pid)["groups"] if g["gid"] == gid), None)}


def _group_of(gid):
    for r in db.q("SELECT DISTINCT project_id FROM job"):
        groups, _m, _s = index(r["project_id"])
        if gid in groups:
            return r["project_id"], groups[gid]
    raise KeyError("no such group")


def _rebuild(pid, g, who, via, positions, drop=None, notes=None):
    clips = {c["key"]: c for c in avsync.load_clips(pid)}
    eff_av = avsync.effective_all()
    keys = [(m["vjob"], m["vrel"]) for m in g["members"] if (m["vjob"], m["vrel"]) not in (drop or set())]
    nodes = {k: clips[k] for k in keys}
    links_of = {k: (eff_av.get(k) or {"links": []})["links"] for k in keys}
    fps_of = {k: float((nodes[k]["m"].get("technical") or {}).get("fps") or 25) for k in keys}
    pos = {k: positions[k] for k in keys}
    lo = min(pos.values())
    if lo:
        pos = {k: p - lo for k, p in pos.items()}
    nts = {k: list((notes or {}).get(k, [])) for k in keys}
    anchor = {"vjob": g["anchor"]["key"][0], "vrel": g["anchor"]["key"][1]} if g["anchor"]["kind"] == "camera" and tuple(g["anchor"]["key"]) in nodes else (
        {"ajob": g["anchor"]["key"][0], "arel": g["anchor"]["key"][1]} if g["anchor"]["kind"] == "recorder" else None)
    return _store_group(pid, nodes, pos, nts, links_of, fps_of, anchor, None, who, via, None)


def nudge(gid, vjob, vrel, delta_frames=None, delta_samples=None, set_samples=None, who="owner", via="page"):
    """Move one angle against the others (frames or samples) and read the new offset back. The group becomes a person's group (locked)."""
    pid, g = _group_of(gid)
    k = (int(vjob), vrel)
    if k not in {(m["vjob"], m["vrel"]) for m in g["members"]}:
        raise KeyError("that clip is not in this group")
    cur = {(m["vjob"], m["vrel"]): m["start_samples"] for m in g["members"]}
    for nm, val in (("The nudge", delta_samples), ("The offset", set_samples)):
        if val is not None:
            avsync._bound_samples(avsync._int(val, nm), G_RATE, nm)
    if delta_frames is not None and abs(float(delta_frames)) > avsync.MAX_SHIFT_S * 120:
        raise ValueError("The nudge is more than 24 hours: check the number")
    fps = float(g["fps"])
    if set_samples is not None:
        cur[k] = int(set_samples)
    else:
        cur[k] += int(delta_samples) if delta_samples is not None else int(round(float(delta_frames or 0) / fps * G_RATE))
    notes = {(m["vjob"], m["vrel"]): [n for n in m.get("notes", []) if not n.startswith("No offset")] for m in g["members"]}
    r = _rebuild(pid, g, who, via, cur, notes=notes)
    ang = next(a for a in r["group"]["angles"] if (a["vjob"], a["vrel"]) == k)
    return {"ok": True, "angle": ang, "group": r["group"]}


def split(gid, vjob, vrel, who="owner", via="page"):
    """Take one clip out of a group. It stays alone (locked) until released; a group left with one clip is dissolved."""
    pid, g = _group_of(gid)
    k = (int(vjob), vrel)
    mem = {(m["vjob"], m["vrel"]): m["start_samples"] for m in g["members"]}
    if k not in mem:
        raise KeyError("that clip is not in this group")
    avsync.put("mc_manual", k, "alone", {"reason": "taken out of a group by hand", "edges": []}, [], sig="manual", note="manual", pending=0)
    avsync.audit_write("mc_split", who, via, gid=gid, vjob=k[0], vrel=k[1])
    rest = {x for x in mem if x != k}
    if len(rest) >= 2:
        _rebuild(pid, g, who, via, mem, drop={k})
    else:
        for x in rest:
            avsync.put("mc_manual", x, "alone", {"reason": "its group had only two clips", "edges": []}, [], sig="manual", note="manual", pending=0)
        avsync.put("mc_release", tuple(g["row"]), "dissolved", {}, [], sig="", note="released")
        avsync.put("mc", tuple(g["row"]), "dissolved", {}, [], sig="", note="released")
        sweep(pid, True, True)
    return {"ok": True}


def rename(gid, name, who="owner", via="page"):
    pid, g = _group_of(gid)
    r = names.set_name(pid, "group", gid, 0, name, who=who, via=via)
    return {"ok": True, "name": (r["effective"] or {}).get("name") or g["name_default"]}


def release(gid, who="owner", via="page"):
    """Give a person's group back to the automatic grouping."""
    pid, g = _group_of(gid)
    avsync.put("mc_release", tuple(g["row"]), "unmatched", {}, [], sig="", note="released")
    for m in g["members"]:
        k = (m["vjob"], m["vrel"])
        if k != tuple(g["row"]):
            if db.one("SELECT 1 FROM av_sync WHERE kind='mc_manual' AND vjob=? AND vrel=?", k):
                avsync.put("mc_release", k, "unmatched", {}, [], sig="", note="released")
    avsync.audit_write("mc_release", who, via, gid=gid)
    sweep(pid, True, True)
    return {"ok": True}
