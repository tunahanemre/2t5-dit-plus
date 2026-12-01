"""Takes: split and chaptered files shown as ONE take in reports and the library. Pure functions; nothing on any drive is touched, renamed or
merged, every file keeps its own row, hash and copy status (they are listed under the take in the JSON and CSV).

What is grouped (inside ONE card only; nothing ever groups across cards):
  * GoPro chapters: GH010007.MP4 + GH020007.MP4 ... (and GX/GOPR/GP forms) with their GL..LRV and .THM files. Same file number = same take.
  * Insta360: VID_<date>_<time>_00_<n>.insv + VID_..._10_<n>.insv (the two lens files) + LRV_..._01_<n>.lrv (proxy). Same stamp and number = one take.
  * Sony and Canon FAT32 splits: a clip that hit the 4 GB file limit continues in the next clip number. Name alone cannot tell that from a new clip,
    so a file is a continuation only when ALL hold: consecutive clip number in the same folder and extension, the previous file is
    4 GB-sized (below 4 GiB, which FAT32 cannot exceed, and not shorter than 3 GB / 3.9 GB without timecode proof), the previous clip is
    nowhere near the 6-hour recording limit, and, when both timecodes can be read, the new file starts where the previous one ended (+/-1 frame).
    Without readable timecodes it is grouped on size and number only and says so ("basis").
Kept as SEPARATE clips on purpose: Canon relay recording (the continuation is on the other card, so a different job) and the 6-hour limit
(the file is over 4 GiB or its clip ran about 6 hours: the camera stopped and started a new clip). Two cards each holding C0001.MP4 are two
clips; a card offloaded twice is one card (see `card_key`), never matched by file name.
"""
from __future__ import annotations
import os, re

FAT32_MAX = 4 * 1024 ** 3                  # a FAT32 file is at most 4 GiB - 1
SPLIT_MIN_TC = 3.0e9                       # a split piece is near the limit; with timecode proof we accept 3 GB and up
SPLIT_MIN_NO_TC = 3.9e9                    # without timecode proof only a piece really at the limit counts
SIX_HOURS_S = 6 * 3600
LIMIT_MARGIN_S = 15 * 60                   # a clip within 15 min of 6 h is a recording-limit clip

GOPRO = re.compile(r"^(?:G([HXLP])(\d{2})(\d{4})|GOPR(\d{4})|GP(\d{2})(\d{4}))\.(MP4|LRV|THM|WAV)$", re.I)
INSTA = re.compile(r"^(VID|LRV|PRO_VID|PRO_LRV)_(\d{8})_(\d{6})_(\d{2})_(\d{3})\.(insv|lrv|mp4)$", re.I)
SONY = re.compile(r"^C(\d{4})\.(MP4|MXF)$", re.I)
SONY_SIDE = re.compile(r"^C(\d{4})M\d{2}\.XML$", re.I)
CANON_MXF = re.compile(r"^([A-Z]\d{3})C(\d{3})_(\w+?)\.(MXF|CRM)$", re.I)
CANON_MP4 = re.compile(r"^MVI_(\d{4})\.MP4$", re.I)
DJI = re.compile(r"^DJI_(\d{4})\.(MP4|MOV)$", re.I)                       # DJI splits at the 4 GB file limit into the next number (DJI manuals)
DJI_SIDE = re.compile(r"^DJI_(\d{4})\.(SRT|LRF)$", re.I)
PANA = re.compile(r"^P(\d{7})\.(MOV|MP4)$", re.I)                         # Panasonic LUMIX on FAT32: consecutive numbers at 4 GB
FUJI = re.compile(r"^DSCF(\d{4})\.(MOV|MP4)$", re.I)                      # Fujifilm X (X-T20 ...): DSCF0622.MOV, splits at about 4 GB into the next number; creation_time is stamped when the file CLOSES
RED_SEG = re.compile(r"^(?P<base>.+)_(?P<seg>\d{3})\.R3D$", re.I)         # RED: <clip>_001.R3D, _002.R3D ... inside the clip's .RDC folder
TIME_TOL_S = 3.0                                                           # creation-time sanity: a chapter starts where the previous one ended, give or take this


def card_key(job):
    """A card is the volume (UUID) or, failing that, the registered card label: never a file name."""
    return (job.get("source_uuid") or job.get("card_label") or job.get("source_name") or "job-%s" % job.get("id")).strip()      # never one shared key for unrelated cards (audit L9)


def _frames(tc, fps):
    from . import tc as _tc
    t = (tc or "").strip()
    return _tc.label_to_frames(t, fps or 25, _tc.is_drop(t))


def _num(name):
    for rx in (SONY, CANON_MXF, CANON_MP4, DJI, PANA, FUJI):
        m = rx.match(name)
        if m:
            if rx is FUJI:
                return ("fuji", "", int(m.group(1)))
            if rx is DJI:
                return ("dji", "", int(m.group(1)))
            if rx is PANA:
                return ("pana", "", int(m.group(1)))
            if rx is SONY:
                return ("sony", "", int(m.group(1)))
            if rx is CANON_MXF:
                return ("canon", m.group(1).upper(), int(m.group(2)))
            return ("canon", "mvi", int(m.group(1)))
    return None


def _continues(prev, cur):
    """-> (True/False, basis text)."""
    a, b = _num(os.path.basename(prev["rel"])), _num(os.path.basename(cur["rel"]))
    if not a or not b or a[0] != b[0] or a[1] != b[1] or b[2] != a[2] + 1:
        return False, ""
    if os.path.dirname(prev["rel"]) != os.path.dirname(cur["rel"]) or os.path.splitext(prev["rel"])[1].lower() != os.path.splitext(cur["rel"])[1].lower():
        return False, ""
    size = prev.get("size") or 0
    if size >= FAT32_MAX:
        return False, ""                                            # FAT32 cannot hold it: not a split piece (exFAT recording-limit clip)
    dur = (prev.get("tech") or {}).get("duration")
    if dur and float(dur) >= SIX_HOURS_S - LIMIT_MARGIN_S:
        return False, ""                                            # the 6-hour limit: the camera started a new clip
    pt, ct = prev.get("tech") or {}, cur.get("tech") or {}
    fps = pt.get("fps") or ct.get("fps") or 25
    f_out, f_in = _frames(pt.get("tc_out"), fps), _frames(ct.get("timecode"), fps)
    if f_out is not None and f_in is not None:
        if abs(f_in - f_out) <= 1 and size >= SPLIT_MIN_TC:
            return True, "timecode continues from the previous file"
        return False, ""
    if a[0] == "fuji":                                                  # no timecode; creation_time is the moment the file closed: the next file closes one of ITS OWN durations after the previous one
        a_t, b_t, d_cur = _ts(pt.get("date")), _ts(ct.get("date")), ct.get("duration")
        if a_t is not None and b_t is not None and d_cur:
            if abs((b_t - a_t) - float(d_cur)) <= TIME_TOL_S and size >= SPLIT_MIN_TC:
                return True, "creation time continues from the previous file (Fujifilm stamps the end of a file)"
            return False, ""
    gap = _time_gap(prev, cur)                                          # no timecode (DJI, Panasonic, phones): the creation times prove it instead
    if gap is not None:
        if abs(gap) <= TIME_TOL_S and size >= SPLIT_MIN_TC:
            return True, "creation time continues from the previous file"
        return False, ""
    if size >= SPLIT_MIN_NO_TC:
        return True, "size at the 4 GB limit and consecutive clip number only (timecode not readable)"
    return False, ""


def _ts(t):
    import datetime
    try:
        return datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def _time_gap(prev, cur):
    """Seconds between the end of `prev` (creation time + duration) and the start of `cur`; None when either time or the duration is unknown."""
    pt, ct = prev.get("tech") or {}, cur.get("tech") or {}
    a, b, d = _ts(pt.get("date")), _ts(ct.get("date")), pt.get("duration")
    if a is None or b is None or not d:
        return None
    return b - (a + float(d))


def sanity(members):
    """The one cheap check on a chaptered take (the join itself is the documented naming rule): the file number can repeat after a card format or on another day, so the
    chapters must also line up: same settings, creation times / timecodes that continue. -> list of plain sentences; empty = fine or not checkable."""
    out = []
    for prev, cur in zip(members, members[1:]):
        pt, ct = prev.get("tech") or {}, cur.get("tech") or {}
        diff = [k for k in ("fps", "width", "height", "codec") if pt.get(k) and ct.get(k) and pt.get(k) != ct.get(k)]
        if diff:
            out.append("%s and %s differ in %s (a repeated file number?)" % (os.path.basename(prev["rel"]), os.path.basename(cur["rel"]), ", ".join(diff)))
            continue
        fps = pt.get("fps") or ct.get("fps") or 25
        f_out, f_in = _frames(pt.get("tc_out"), fps), _frames(ct.get("timecode"), fps)
        if f_out is not None and f_in is not None:
            if abs(f_in - f_out) > max(2, int(round(fps * TIME_TOL_S))):
                out.append("timecode does not continue from %s to %s (%+d frames)" % (os.path.basename(prev["rel"]), os.path.basename(cur["rel"]), f_in - f_out))
            continue
        gap = _time_gap(prev, cur)
        if gap is not None and abs(gap) > 60:
            out.append("%s starts %.0f s %s the end of %s (a repeated file number?)" % (os.path.basename(cur["rel"]), abs(gap), "after" if gap > 0 else "before", os.path.basename(prev["rel"])))
    return out


def _agg(members, kind, basis, note="", sidecars=(), flags=()):
    ms = list(members)
    return {"id": ms[0]["rel"], "members": [m["rel"] for m in ms], "sidecars": [s["rel"] for s in sidecars], "kind": kind, "basis": basis, "note": note,
            "n": len(ms) + len(list(sidecars)), "flags": list(flags)}


def group(files):
    """files: [{'rel','size','tech':{duration,timecode,tc_out,fps}}] of ONE card -> list of takes in rel order. Every file is in exactly one take."""
    byrel = {f["rel"]: f for f in files}
    used, takes = set(), []

    def take(members, kind, basis, note="", sidecars=(), flags=()):
        for m in list(members) + list(sidecars):
            used.add(m["rel"])
        takes.append(_agg(members, kind, basis, note, sidecars, flags))

    # GoPro chapters, proxies, thumbnails and RAW audio, and burst / time-lapse series (the naming rules live in gopro.py)
    from . import gopro
    byrel = {f["rel"]: f for f in files}
    for gt in gopro.group(files):
        mem = [byrel[r] for r in gt["members"]]
        side = [byrel[r] for r in gt["sidecars"]]
        if gt["kind"] == "series":
            tk = _agg(mem, "series", "same burst / time-lapse group number", "", (), ())
            for m in mem:
                used.add(m["rel"])
            tk["gopro"] = gt
            takes.append(tk)
            continue
        if len(mem) == 1 and not side:
            continue
        note = ("chapter %s missing" % ", ".join("%02d" % c for c in gt["missing"])) if gt["missing"] else ""
        fl = ([("chapter %s missing: the take is incomplete" % ", ".join("%02d" % c for c in gt["missing"]))] if gt["missing"] else []) + (sanity(mem) if len(mem) > 1 else [])
        take(mem, "chapters" if len(mem) > 1 else "single", "file number %s, chapters in name order" % gt["number"], note, side, fl)
        takes[-1]["gopro"] = gt

    # Insta360
    ins = {}
    for f in files:
        m = INSTA.match(os.path.basename(f["rel"]))
        if m:
            ins.setdefault((os.path.dirname(f["rel"]), m.group(2), m.group(3), m.group(5)), []).append((m.group(1).upper(), m.group(4), f))
    for key, items in sorted(ins.items()):
        vids = sorted([(l, f) for k, l, f in items if "VID" in k], key=lambda x: x[0])
        side = [f for k, l, f in items if "LRV" in k]
        if not vids or (len(vids) == 1 and not side):
            continue
        take([f for _, f in vids], "lens files" if len(vids) > 1 else "single", "same recording stamp %s_%s and number %s" % (key[1], key[2], key[3]), "", side)

    # RED: <clip>_001.R3D, _002.R3D ... in one folder are the segments of ONE clip
    red = {}
    for f in files:
        m = RED_SEG.match(os.path.basename(f["rel"]))
        if m:
            red.setdefault((os.path.dirname(f["rel"]), m.group("base")), []).append((int(m.group("seg")), f))
    for (d, base), items in sorted(red.items()):
        items.sort(key=lambda x: x[0])
        if len(items) < 2:
            continue
        segs = [s for s, _ in items]
        miss = [s for s in range(1, max(segs) + 1) if s not in segs]
        fl = (["segment %s missing: the clip is incomplete" % ", ".join("%03d" % s for s in miss)] if miss else []) + sanity([f for _, f in items])
        take([f for _, f in items], "segments", "same clip name %s, segments in number order" % base, "segment %s missing" % ", ".join("%03d" % s for s in miss) if miss else "", (), fl)

    # Sony / Canon / DJI / Panasonic FAT32 splits (and Sony XML, DJI SRT sidecars)
    cand = sorted([f for f in files if f["rel"] not in used and _num(os.path.basename(f["rel"]))], key=lambda f: f["rel"])
    side_sony = {}
    for f in files:
        m = SONY_SIDE.match(os.path.basename(f["rel"]))
        if m:
            side_sony[(os.path.dirname(f["rel"]), int(m.group(1)))] = f
    i = 0
    while i < len(cand):
        run, basis = [cand[i]], []
        while i + 1 < len(cand):
            ok, why = _continues(run[-1], cand[i + 1])
            if not ok:
                break
            run.append(cand[i + 1]); basis.append(why); i += 1
        i += 1
        sc = []
        for r in run:
            n = _num(os.path.basename(r["rel"]))
            s = side_sony.get((os.path.dirname(r["rel"]), n[2])) if n and n[0] == "sony" else None
            if s and s["rel"] not in used:
                sc.append(s)
            if n and n[0] == "dji":
                sc += [f for f in files if f["rel"] not in used and os.path.dirname(f["rel"]) == os.path.dirname(r["rel"]) and DJI_SIDE.match(os.path.basename(f["rel"])) and int(DJI_SIDE.match(os.path.basename(f["rel"])).group(1)) == n[2]]
        if len(run) > 1:
            weak = any("only" in b for b in basis)
            take(run, "split", basis[0] if len(set(basis)) == 1 else "; ".join(sorted(set(basis))),
                 "joined on size and clip number only; check the timecode by eye" if weak else "", sc)
        elif sc:
            take(run, "single", "", "", sc)
        else:
            continue
    for f in files:
        if f["rel"] not in used:
            takes.append(_agg([f], "single", ""))
            used.add(f["rel"])
    takes.sort(key=lambda t: t["id"])
    return takes


def title(t):
    gp = t.get("gopro")
    if gp:                                                          # a GoPro take reads as ONE clip: "GoPro 8953 · 3 chapters" (the file names are in gp["line"], the proxy / thumbnail files never)
        from . import gopro
        return gopro.label(gp)
    base = os.path.basename(t["id"])
    if t["kind"] in ("single",) and not t["sidecars"]:
        return base
    parts = len(t["members"])
    bits = []
    if parts > 1:
        bits.append("%d %s" % (parts, "chapters" if t["kind"] == "chapters" else ("lens files" if t["kind"] == "lens files" else "parts")))
    if t["sidecars"]:
        bits.append("+%d sidecar%s" % (len(t["sidecars"]), "" if len(t["sidecars"]) == 1 else "s"))
    return "%s (%s)" % (base, ", ".join(bits)) if bits else base


def dedupe_by_card(rows):
    """rows: dicts with 'card_key', 'rel', 'checksum', 'job_id'. The same card offloaded twice counts once (latest job wins);
    the same file NAME on two cards stays two clips, and the same name with a different checksum on one card is kept too."""
    best = {}
    for r in rows:
        k = (r["card_key"], r["rel"], r.get("checksum") or "")
        if k not in best or r["job_id"] > best[k]["job_id"]:
            best[k] = r
    return [best[k] for k in sorted(best, key=lambda k: (-best[k]["job_id"], k[1]))]
