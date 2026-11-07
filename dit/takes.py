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


def card_key(job):
    """A card is the volume (UUID) or, failing that, the registered card label: never a file name."""
    return (job.get("source_uuid") or job.get("card_label") or job.get("source_name") or "job-%s" % job.get("id")).strip()      # never one shared key for unrelated cards (audit L9)


def _frames(tc, fps):
    m = re.match(r"^(\d+):(\d+):(\d+)[:;.](\d+)$", (tc or "").strip())
    if not m:
        return None
    h, mi, s, f = (int(x) for x in m.groups())
    return ((h * 60 + mi) * 60 + s) * int(round(fps or 25)) + f


def _num(name):
    for rx in (SONY, CANON_MXF, CANON_MP4):
        m = rx.match(name)
        if m:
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
    if size >= SPLIT_MIN_NO_TC:
        return True, "size at the 4 GB limit and consecutive clip number only (timecode not readable)"
    return False, ""


def _agg(members, kind, basis, note="", sidecars=()):
    ms = list(members)
    return {"id": ms[0]["rel"], "members": [m["rel"] for m in ms], "sidecars": [s["rel"] for s in sidecars], "kind": kind, "basis": basis, "note": note,
            "n": len(ms) + len(list(sidecars))}


def group(files):
    """files: [{'rel','size','tech':{duration,timecode,tc_out,fps}}] of ONE card -> list of takes in rel order. Every file is in exactly one take."""
    byrel = {f["rel"]: f for f in files}
    used, takes = set(), []

    def take(members, kind, basis, note="", sidecars=()):
        for m in list(members) + list(sidecars):
            used.add(m["rel"])
        takes.append(_agg(members, kind, basis, note, sidecars))

    # GoPro chapters
    g = {}
    for f in files:
        m = GOPRO.match(os.path.basename(f["rel"]))
        if not m:
            continue
        if m.group(3):
            num, chap, kindl = m.group(3), int(m.group(2)), m.group(1).upper()
        elif m.group(4):
            num, chap, kindl = m.group(4), 0, "H"
        else:
            num, chap, kindl = m.group(6), int(m.group(5)), "H"
        ext = m.group(7).upper()
        g.setdefault((os.path.dirname(f["rel"]), num), []).append((chap, ext, kindl, f))
    for (d, num), items in sorted(g.items()):
        vids = sorted([(c, f) for c, e, k, f in items if e == "MP4" and k != "L"], key=lambda x: x[0])
        side = [f for c, e, k, f in items if not (e == "MP4" and k != "L")]
        if not vids:
            continue
        chaps = [c for c, _ in vids]
        miss = [c for c in range(min(chaps), max(chaps) + 1) if c not in chaps] if len(chaps) > 1 else []
        note = ("chapter %s missing" % ", ".join("%02d" % c for c in miss)) if miss else ""
        if len(vids) == 1 and not side:
            continue
        take([f for _, f in vids], "chapters" if len(vids) > 1 else "single", "file number %s, chapters in name order" % num, note, side)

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

    # Sony / Canon FAT32 splits (and Sony XML sidecars)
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
