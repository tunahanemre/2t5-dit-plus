"""Clip and reel gap check (card safety C). Pure reads of the database: the jobs and files of both Macs, per CAMERA UNIT (project + normalized camera label).

Why not the old expect.gaps(): it read the reel number of a RED or Blackmagic name as the clip number, dropped every name it did not understand, cut counters at midnight and
never saw a missing card. This module follows each family's counter (ident.CLIPNAMES), per reel or across cards and days, reports reel gaps, counts every file it could not read,
and lets a named person mark a gap explained (append-only gap_note). Information only: a gap never blocks an offload, a copy or a day close.
"""
from __future__ import annotations
import hashlib, json, os, re, threading
from . import db, ident, meta, takes, expect, safetyutil, audit, seqtitle
from .categories import PROXY_DIRS

SIDE_EXT = {".xml", ".srt", ".lrf", ".lrv", ".thm", ".aae", ".mhl", ".txt", ".json", ".cif", ".bim", ".rmd", ".mif", ".ale", ".sidecar", ".csv", ".xmp", ".pdf", ".html", ".log"}
AUDIO_EXT = {".wav", ".mp3", ".aac", ".m4a", ".bwf"}
FINAL_STATES = ("done", "one_copy", "attention")          # a failed, cancelled or queued job never counts as arrived
GEN = 0                                                   # bumped when a job reaches a final state, a gap_note is written, or the peer's job_file / gap_note rows are applied
_CACHE = {}
_LAST = {}                                                # project_id -> the newest report built, kept after bump() so the tile chip can show it while a new one is built
_WARMING = set()                                          # projects a background rebuild is running for (one at a time per project)
_LOCK = threading.Lock()
MAX_KEYS = 500


def bump():
    """Drop the cached reports (the last one stays as the tile chip's stand-in until the new one is built)."""
    global GEN
    with _LOCK:
        GEN += 1
        _CACHE.clear()


def reset():
    """A different database (tests): forget everything, including the stand-in reports."""
    bump()
    with _LOCK:
        _LAST.clear()


def norm_label(s):
    return " ".join(str(s or "").split()).casefold()


# ---------------------------------------------------------------------------------------------------------------------------------- parse
_RX = {r["id"]: [re.compile(x, re.I) for x in r["rules"]] for r in ident.CLIPNAMES}


def parse(family_id, stem):
    """-> dict of the groups the family's first matching rule found (digits as ints), or None."""
    for rx in _RX.get(family_id, ()):
        m = rx.match(stem)
        if m:
            g = {k: v for k, v in m.groupdict().items() if v is not None}
            out = {"width": len(g.get("clip", ""))}
            if "clip" in g:
                out["clip"] = int(g["clip"])
            if "reel" in g:
                out["reel"] = int(g["reel"])
            if "cam" in g:
                out["cam"] = g["cam"].upper()
            if "series" in g:
                out["series"] = g["series"].upper()
            if "folder" in g:
                out["folder"] = int(g["folder"])
            out["chapter"] = g.get("chapter")
            out["seg"] = g.get("seg")
            return out
    return None


def number_of(family_id, p):
    """The one number that orders clips of a family: Canon C001..C999 then D001.. continue; LUMIX folder and clip are one 7-digit counter."""
    n = p.get("clip")
    if n is None:
        return None
    if family_id == "canon_cinema":
        return (1000 if p.get("series") == "D" else 0) + n
    if family_id == "lumix":
        return p.get("folder", 0) * 10000 + n
    return n


def detect_family(stems, brand_hint="", exts=None):
    """Pick the family whose rules match the most file names (a camera brand hint adds half a point). -> row or None.
    `exts` (one per stem) keeps picture files out of the sound-recorder families and sound files out of the picture families.
    A tie that the brand hint cannot break (phone and Canon photo names are the same) is NOT guessed: the row comes back with the gap check off and the reason in words."""
    scored = []
    hint = (brand_hint or "").lower()
    for row in ident.CLIPNAMES:
        if row.get("auto") is False:
            continue
        n = 0
        for i, s in enumerate(stems):
            if exts is not None and (exts[i] in AUDIO_EXT) != bool(row.get("sound")):
                continue
            if parse(row["id"], s):
                n += 1
        if n == 0:
            continue
        scored.append((n + (0.5 if any(b in hint for b in row.get("brands", ())) else 0.0), row))
    if not scored:
        return None
    top = max(s for s, _ in scored)
    tied = [r for s, r in scored if s == top]
    if len(tied) > 1:
        names = " or ".join(r["name"] for r in tied[:3])
        return {**tied[0], "gap_default": False, "ambiguous": True, "why_off": "the file names fit more than one kind of camera (%s) and the camera brand is not set, so no gap is reported. Set the camera brand to turn the check on" % names}
    return tied[0]


def fmt(family_id, p, n=None):
    """The words a person reads for one clip number."""
    n = number_of(family_id, p) if n is None else n
    cam, reel = p.get("cam", ""), p.get("reel")
    if family_id in ("arri", "venice"):
        return "%s%03dC%03d" % (cam, reel or 0, n)
    if family_id == "red":
        return "%s%03d_C%03d" % (cam, reel or 0, n)
    if family_id == "bmd":
        return "%s%03d_C%03d" % (cam, reel or 0, n)
    if family_id == "canon_cinema":
        return "%s%03d%s%03d" % (cam, reel or 0, "D" if n >= 1000 else "C", n % 1000)
    if family_id == "sony":
        return "C%04d" % n
    if family_id == "dji":
        return "DJI_%04d" % n
    if family_id == "lumix":
        return "P%07d" % n
    if family_id in ("gopro", "canon_eos", "iphone"):
        return "clip %04d" % n
    return "clip %0*d" % (max(3, p.get("width", 4)), n)


def reel_label(p, reel):
    return "%s%03d" % (p.get("cam", ""), reel)


# ---------------------------------------------------------------------------------------------------------------------------------- collect
def _jobs(project_id):
    return db.q("SELECT j.id, j.state, j.day_id, j.card_label, j.source_uuid, j.source_name, j.camera_id, j.started, j.created, j.finished, c.label AS cam_label, c.brand, c.model "
                "FROM job j LEFT JOIN camera c ON c.id=j.camera_id WHERE j.project_id=? AND j.state IN (%s) ORDER BY j.id" % ",".join("'%s'" % s for s in FINAL_STATES), (project_id,))


def _job_time(j):
    r = db.one("SELECT MIN(json_extract(meta_json,'$.technical.date')) d FROM clip WHERE job_id=?", (j["id"],))
    if r and r["d"]:
        return str(r["d"]), True
    return str(j.get("started") or j.get("created") or ""), False


def _units(project_id):
    """{normalized camera label: {label, camera_ids, jobs}}"""
    units = {}
    for j in _jobs(project_id):
        u = units.setdefault(norm_label(j.get("cam_label")), {"label": j.get("cam_label") or "", "camera_ids": set(), "jobs": [], "brand": ""})
        if j.get("camera_id"):
            u["camera_ids"].add(j["camera_id"])
        u["brand"] = u["brand"] or ("%s %s" % (j.get("brand") or "", j.get("model") or "")).strip()
        u["jobs"].append(j)
    return units


def _explanations(project_id, label_norm):
    rows = db.q("SELECT * FROM gap_note WHERE project_id=? ORDER BY id", (project_id,))
    rows = [r for r in rows if norm_label(r["camera_label"]) == label_norm]
    by_id = {r["id"]: r for r in rows}
    cancelled = set()
    for r in rows:
        if r["kind"] == "reopen" and r.get("ref") in by_id and by_id[r["ref"]]["kind"] == "explain":      # a reopen of another unit's row is ignored (spec 3.1)
            cancelled.add(r["ref"])
    keys = {}
    for r in rows:
        if r["kind"] == "explain" and r["id"] not in cancelled:
            for k in json.loads(r["keys_json"] or "[]"):
                keys[k] = {"id": r["id"], "who": r["who"], "note": r["note"], "ts": r["ts"], "via": r["via"], "title": r.get("title")}
    return keys, rows


def _key(*parts):
    return json.dumps(list(parts), separators=(",", ":"), ensure_ascii=False)


def _ranges(missing):
    out, cur = [], []
    for n in missing:
        if cur and n == cur[-1] + 1:
            cur.append(n)
        else:
            if cur:
                out.append(cur)
            cur = [n]
    if cur:
        out.append(cur)
    return out


def _unit_report(project_id, norm, u, day_id=None):
    jobs = u["jobs"]
    infos = {}
    guessed = False
    for j in jobs:
        t, real = _job_time(j)
        guessed = guessed or not real
        infos[j["id"]] = {"time": t, "job": j, "ck": takes.card_key(j), "label": j.get("card_label") or j.get("source_name") or "job %s" % j["id"]}
    files = []
    stems = []
    for j in jobs:
        for f in db.q("SELECT rel, size FROM job_file WHERE job_id=?", (j["id"],)):
            ext = os.path.splitext(f["rel"])[1].lower()
            if ext in SIDE_EXT:
                continue
            if any(p in PROXY_DIRS for p in f["rel"].lower().replace("\\", "/").split("/")[:-1]):
                continue                          # camera proxies (Sony SUB, Proxy folders) are copies of clips, not clips
            files.append((j["id"], f["rel"], f["size"] or 0, ext))
            stems.append(os.path.splitext(os.path.basename(f["rel"]))[0])
    cand = [(s, e) for s, (_, _, _, e) in zip(stems, files) if e in meta.MEDIA_EXT or e in meta.STILL_EXT]
    row = detect_family([s for s, _ in cand], u["brand"], exts=[e for _, e in cand])
    cam_exp = {}
    for cid in sorted(u["camera_ids"]):
        try:
            cam_exp = expect.effective(project_id, None, cid)
            break
        except Exception:
            pass
    rep = {"camera_id": min(u["camera_ids"]) if u["camera_ids"] else None, "label": u["label"] or "camera not chosen", "unit": norm, "job_ids": [j["id"] for j in jobs], "family": row["id"] if row else None,
           "naming": {"rule": row["id"], "evidence": row["evidence"]["naming"]} if row else None, "counter": None, "cards": [], "clips": 0,
           "clip_gaps": [], "reel_gaps": [], "restarts": [], "unparsed": {"count": 0, "examples": [], "explained": 0, "items": []}, "off": None, "order_guessed": guessed}
    for j in sorted(jobs, key=lambda j: (infos[j["id"]]["time"], j["id"])):
        if infos[j["id"]]["label"] not in rep["cards"]:
            rep["cards"].append(infos[j["id"]]["label"])
    rep["title_gaps"], rep["title_check"] = [], "skipped: not a cinema camera with numbered card titles"
    if u["label"] and seqtitle.eligible(row["id"] if row else None, u["brand"], bool(row and row.get("ambiguous"))):
        tex, _ = _explanations(project_id, norm)
        ents = [{"ck": infos[j["id"]]["ck"], "title": (j.get("card_label") or j.get("source_name") or "").strip(), "label": infos[j["id"]]["label"]}
                for j in sorted(jobs, key=lambda j: (infos[j["id"]]["time"], j["id"]))]
        rep["title_gaps"] = seqtitle.title_gaps(norm, u["label"], ents, tex)
        rep["title_check"] = "checked"
    if row is None:
        rep["summary"] = "no clip file names were recognized"
        return rep
    if not row["gap_default"]:
        rep["off"] = row.get("why_off") or "gap check is off for this camera family"
        rep["summary"] = "gap check off: " + rep["off"]
        return rep
    # ---- parse, skip, collapse
    clips = {}                                    # (reel, ord) -> clip entry per card_key
    unparsed = []
    for jid, rel, size, ext in files:
        if ext in AUDIO_EXT and not row.get("sound"):
            continue
        if not (ext in meta.MEDIA_EXT or (row.get("shares_stills") and ext in meta.STILL_EXT)):
            continue
        stem = os.path.splitext(os.path.basename(rel))[0]
        p = parse(row["id"], stem)
        if p is None:
            unparsed.append({"rel": rel, "job": jid, "card": infos[jid]["label"]})
            continue
        n = number_of(row["id"], p)
        if n is None:
            continue
        key = (infos[jid]["ck"], p.get("cam"), p.get("reel"), n)
        e = clips.setdefault(key, {"ck": infos[jid]["ck"], "card": infos[jid]["label"], "job": jid, "p": p, "n": n, "reel": p.get("reel"), "rel": rel, "size": size, "time": infos[jid]["time"]})
        e["size"] = max(e["size"], size)
    rep["clips"] = len(clips)
    rep["unparsed"].update(count=len(unparsed), examples=[os.path.basename(x["rel"]) for x in unparsed[:10]], items=unparsed[:200])
    cards = {}                                    # card_key -> {label, time}
    for e in clips.values():
        i = next(v for v in infos.values() if v["ck"] == e["ck"])
        cards[e["ck"]] = {"label": i["label"], "time": i["time"]}
    order = sorted(cards, key=lambda c: (cards[c]["time"], c))
    reel_counted = row["reel_counted"]
    explained, _rows = _explanations(project_id, norm)
    fam = row["id"]
    run_notes = []

    def mk_gap(kind, keys, first, last, count, cards_touched, before, after, hint, text_between):
        ex = [k for k in keys if k in explained]
        g = {"kind": kind, "id": hashlib.sha1("".join(sorted(keys)).encode()).hexdigest()[:16], "keys": keys[:MAX_KEYS], "keys_truncated": len(keys) > MAX_KEYS, "from": first, "to": last, "count": count,
             "touches_cards": sorted(set(cards_touched)), "between": {"before": before, "after": after}, "hint": hint, "text": text_between,
             "explained": explained[ex[0]] if ex and len(ex) == len(keys[:MAX_KEYS]) else None, "open_keys": [k for k in keys[:MAX_KEYS] if k not in explained]}
        return g

    # ---- the counter mode of the camera
    mode = (cam_exp.get("counter") or "auto")
    basis = "camera setting: %s" % mode if mode in ("per_card", "continuous") else None
    if reel_counted:
        mode = "per_reel"
        basis = "family default (each reel counts from 001)"
    else:
        default = row["counter"] if row["counter"] in ("continuous", "per_card") else "continuous"
        stream = {}
        for e in clips.values():
            r = stream.setdefault(e["ck"], [10 ** 9, -1])
            r[0], r[1] = min(r[0], e["n"]), max(r[1], e["n"])
        if mode not in ("per_card", "continuous"):
            cont = rest = 0
            for a, b in zip(order, order[1:]):
                if a in stream and b in stream:
                    if stream[b][0] == stream[a][1] + 1:
                        cont += 1
                    elif stream[b][0] <= stream[a][1]:
                        rest += 1
            if cont and not rest:
                mode, basis = "continuous", "observed: counters continue across cards (%s)" % ", ".join("%s ends %s, %s starts %s" % (cards[a]["label"], stream[a][1], cards[b]["label"], stream[b][0]) for a, b in list(zip(order, order[1:]))[:2])
            elif rest and not cont:
                mode, basis = "per_card", "observed: each card starts again"
            elif rest and cont:
                mode, basis = "per_card", "observed: mixed, treated as one counter per card"
            else:
                mode, basis = default, "family default (not enough cards to tell)"
    rep["counter"] = {"mode": mode, "basis": basis, "evidence": row["evidence"]["counter"], "order_guessed": guessed}
    unv = " (counter rule for %s is unverified)" % row["name"] if row["evidence"]["counter"] == "unverified" else ""
    half = 10 ** max((e["p"].get("width", 4) for e in clips.values()), default=4) // 2

    # ---- clip gaps
    series = {}
    if reel_counted:
        for e in clips.values():
            series.setdefault((e["p"].get("cam"), e["reel"]), []).append(e)
        runs = [(k, v) for k, v in sorted(series.items(), key=lambda kv: (str(kv[0][0]), kv[0][1] or 0))]
        run_list = []
        for k, v in runs:
            first_card = min(v, key=lambda e: (cards[e["ck"]]["time"], e["ck"]))["ck"]
            run_list.append((reel_label(v[0]["p"], k[1]), first_card, v))
    else:
        run_list = []
        if mode == "per_card":
            for ck in order:
                run_list.append(("", ck, [e for e in clips.values() if e["ck"] == ck]))
        else:
            cur, cur_ck, prev_max = [], None, None
            for ck in order:
                es = [e for e in clips.values() if e["ck"] == ck]
                if not es:
                    continue
                mn, mx = min(e["n"] for e in es), max(e["n"] for e in es)
                if prev_max is not None and mn <= prev_max:
                    run_list.append(("", cur_ck, cur))
                    cur, cur_ck = [], None
                    if prev_max - mn > half:
                        run_notes.append("Counter wrapped past %s on %s." % (prev_max, cards[ck]["label"]))
                    else:
                        run_notes.append("Counter restarted at %s on %s." % (fmt(fam, es[0]["p"], mn), cards[ck]["label"]))
                if cur_ck is None:
                    cur_ck = ck
                cur += es
                prev_max = mx
            if cur:
                run_list.append(("", cur_ck, cur))
    for series_id, run_ck, es in run_list:
        by_n = {}
        for e in es:
            by_n.setdefault(e["n"], []).append(e)
        nums = sorted(by_n)
        miss = [n for a, b in zip(nums, nums[1:]) for n in range(a + 1, b)] if len(nums) > 1 else []
        for rg in _ranges(miss):
            a, b = rg[0] - 1, rg[-1] + 1
            # the nearest observed clips on each side
            before = max((e for e in by_n[max(x for x in nums if x < rg[0])]), key=lambda e: e["size"])
            after = by_n[min(x for x in nums if x > rg[-1])][0]
            if before["ck"] == after["ck"] and len(rg) > 5000:
                continue                              # a wrap inside one card, not a real gap
            keys = [_key("clip", norm, series_id, run_ck, n) for n in rg]
            p0 = before["p"]
            first, last = fmt(fam, p0, rg[0]), fmt(fam, p0, rg[-1])
            hint = None
            if takes.SPLIT_MIN_TC <= before["size"] < takes.FAT32_MAX:
                hint = "%s is %.1f GB, the size where this camera splits, so %s may be its second part." % (fmt(fam, p0, before["n"]), before["size"] / 1e9, first)
            what = "No clip %s" % first if len(rg) == 1 else "No clips %s to %s (%d clips)" % (first, last, len(rg))
            if before["ck"] != after["ck"]:
                text = "%s %s found between card %s (ends %s) and card %s (starts %s). Check whether a card is missing." % (what, "was" if len(rg) == 1 else "were", before["card"], fmt(fam, p0, before["n"]), after["card"], fmt(fam, after["p"], after["n"]))
            else:
                text = "%s %s found between %s and %s on card %s. Check whether a clip is missing." % (what, "was" if len(rg) == 1 else "were", fmt(fam, p0, before["n"]), fmt(fam, after["p"], after["n"]), before["card"])
            g = mk_gap("clip", keys, first, last, len(rg), [before["card"], after["card"]], {"card": before["card"], "rel": before["rel"]}, {"card": after["card"], "rel": after["rel"]}, hint, text + unv)
            g["touches_keys"] = sorted({before["ck"], after["ck"]})
            rep["clip_gaps"].append(g)
    rep["restarts"] = [{"text": t} for t in run_notes]
    # ---- reel gaps
    if reel_counted:
        per_cam = {}
        for e in clips.values():
            per_cam.setdefault(e["p"].get("cam"), {}).setdefault(e["ck"], set()).add(e["reel"])
        for cam, bycard in sorted(per_cam.items(), key=lambda kv: str(kv[0])):
            ords = [c for c in order if c in bycard]
            allr = {}
            cur, cur_ck, prev_max = set(), None, None
            runs_r = []
            for ck in ords:
                mn, mx = min(bycard[ck]), max(bycard[ck])
                if prev_max is not None and mn <= prev_max and not (mn == prev_max):
                    runs_r.append((cur_ck, cur)); cur, cur_ck = set(), None
                    run_notes.append("Reel counter restarted at %s%03d on %s." % (cam, mn, cards[ck]["label"]))
                if cur_ck is None:
                    cur_ck = ck
                cur |= bycard[ck]
                prev_max = max(prev_max or 0, mx)
            if cur:
                runs_r.append((cur_ck, cur))
            for run_ck, rs in runs_r:
                srt = sorted(rs)
                for a, b in zip(srt, srt[1:]):
                    for rg in _ranges(list(range(a + 1, b))):
                        keys = [_key("reel", norm, cam, run_ck, n) for n in rg]
                        first, last = "%s%03d" % (cam, rg[0]), "%s%03d" % (cam, rg[-1])
                        text = ("No card with reel %s was offloaded (%s%03d and %s%03d were). Check whether a card is missing." % (first, cam, a, cam, b)) if len(rg) == 1 else \
                               ("No cards with reels %s to %s were offloaded (%s%03d and %s%03d were). Check whether cards are missing." % (first, last, cam, a, cam, b))
                        touching = [cards[c]["label"] for c in bycard if (a in bycard[c] or b in bycard[c])]
                        g = mk_gap("reel", keys, first, last, len(rg), touching, {"reel": "%s%03d" % (cam, a)}, {"reel": "%s%03d" % (cam, b)}, None, text + unv)
                        g["touches_keys"] = [c for c in bycard if (a in bycard[c] or b in bycard[c])]
                        rep["reel_gaps"].append(g)
        rep["restarts"] = [{"text": t} for t in run_notes]
    # ---- one warning per break: where a card-title gap names the same missing reel, it replaces the reel gap read from the clip names (the title warning needs a typed reason)
    if rep["title_gaps"] and rep["reel_gaps"]:
        cov = set()
        for tg in rep["title_gaps"]:
            for k in tg["keys"]:
                kk = json.loads(k)
                if kk[1] == "gap":
                    cov.add((kk[3], kk[5]))
        rep["reel_gaps"] = [g for g in rep["reel_gaps"] if not all((json.loads(k)[2], json.loads(k)[4]) in cov for k in g["keys"])]
    # ---- unparsed
    ukeys =[_key("unparsed", norm, x["rel"]) for x in unparsed]
    rep["unparsed"]["explained"] = sum(1 for k in ukeys if k in explained)
    rep["unparsed"]["count_open"] = rep["unparsed"]["count"] - rep["unparsed"]["explained"]
    rep["summary"] = "%d clip gap%s, %d reel gap%s%s" % (sum(1 for g in rep["clip_gaps"] if g["open_keys"]), "" if sum(1 for g in rep["clip_gaps"] if g["open_keys"]) == 1 else "s",
                                                           sum(1 for g in rep["reel_gaps"] if g["open_keys"]), "" if sum(1 for g in rep["reel_gaps"] if g["open_keys"]) == 1 else "s",
                                                           (", %d file name%s not understood" % (rep["unparsed"]["count"], "" if rep["unparsed"]["count"] == 1 else "s")) if rep["unparsed"]["count"] else "")
    return rep


# ---------------------------------------------------------------------------------------------------------------------------------- expected cards
def expected_cards(project_id, day_id):
    """Cards the production said it expects on a shooting day versus the cards that arrived (done) or arrived with one copy. Old `cards` values that are card SIZES are ignored."""
    try:
        exp = expect.get("day", day_id)
    except KeyError:
        return None
    labels = exp.get("card_labels")
    if not labels:
        old = exp.get("cards") or []
        labels = [x for x in old if not str(x).strip().isdigit()] if old and not any(str(x).strip().isdigit() for x in old) else []
    labels = [str(x).strip().upper() for x in labels if str(x).strip()]
    if not labels:
        return None
    done, one = set(), set()
    for j in db.q("SELECT state, card_label FROM job WHERE day_id=?", (day_id,)):
        k = str(j["card_label"] or "").strip().upper()
        if j["state"] == "done":
            done.add(k)
        elif j["state"] in ("one_copy", "attention"):
            one.add(k)
    exp_set = list(dict.fromkeys(labels))
    explained, _ = _explanations(project_id, "")
    missing = [x for x in exp_set if x not in done and x not in one]
    return {"day_id": day_id, "expected": exp_set, "arrived": [x for x in exp_set if x in done], "one_copy": [x for x in exp_set if x in one and x not in done],
            "missing": missing, "explained": [x for x in missing if _key("card", day_id, x.casefold()) in explained]}


# ---------------------------------------------------------------------------------------------------------------------------------- public
def compute(project_id, camera_id=None, day_id=None):
    """GET /api/gaps. Cached per project with the generation counter."""
    with _LOCK:
        hit = _CACHE.get(project_id)
        gen = GEN
    if hit is None:
        cams = []
        for norm, u in sorted(_units(project_id).items()):
            cams.append(_unit_report(project_id, norm, u))
        hit = {"project_id": project_id, "computed_at": db.now(), "cameras": cams}
        with _LOCK:
            _LAST[project_id] = hit
            if gen == GEN:
                _CACHE[project_id] = hit
    return _assemble(project_id, hit, camera_id, day_id)


def _assemble(project_id, hit, camera_id=None, day_id=None):
    """The cached per-camera reports plus the expected cards of each day (read fresh, they are cheap and do not depend on any camera)."""
    cams = hit["cameras"]
    if camera_id:
        cams = [c for c in cams if c["camera_id"] == int(camera_id) or int(camera_id) in (c.get("camera_ids") or [])]
    days = [d["id"] for d in db.q("SELECT id FROM shoot_day WHERE project_id=?", (project_id,))]
    ex = [x for x in (expected_cards(project_id, d) for d in days if not day_id or d == int(day_id)) if x]
    out = []
    for c in cams:
        c = dict(c)
        c["expected_cards"] = ex[-1] if ex else None
        c["expected_all"] = ex
        out.append(c)
    open_ = sum(1 for c in out for g in c["clip_gaps"] + c["reel_gaps"] + c.get("title_gaps", []) if g["open_keys"]) + sum(len(x["missing"]) - len(x["explained"]) for x in ex)
    expl = sum(1 for c in out for g in c["clip_gaps"] + c["reel_gaps"] + c.get("title_gaps", []) if not g["open_keys"])
    return {"project_id": project_id, "computed_at": hit["computed_at"], "cameras": out, "expected_all": ex,
            "totals": {"open": open_, "explained": expl, "unparsed": sum(c["unparsed"]["count"] for c in out)}}


def warm(project_id):
    """Build the report for a project in a background thread (one at a time per project), so a tile whose report is cold fills in by itself."""
    with _LOCK:
        if project_id in _WARMING or project_id in _CACHE:
            return False
        _WARMING.add(project_id)

    def run():
        try:
            compute(project_id)
        except Exception:
            pass
        finally:
            with _LOCK:
                _WARMING.discard(project_id)
    threading.Thread(target=run, name="dit-gaps-warm", daemon=True).start()
    return True


def card_gaps(job_id, warm_only=False):
    """Open gaps that touch THIS card (its own clips border them). -> {"clip": [...], "reel": [...], "unparsed": n, "count": n, "not_checked": [...]} or None when warm_only and no report exists yet.
    warm_only never builds a report on the caller's thread: it answers from the cache, or from the last report while a new one is built in the background."""
    jr = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not jr:
        return None
    pid = jr["project_id"]
    if warm_only:
        with _LOCK:
            hit = _CACHE.get(pid)
            stale = hit is None
            hit = hit or _LAST.get(pid)
        if stale:
            warm(pid)
        if hit is None:
            return None
        res = _assemble(pid, hit)
    else:
        res = compute(pid)
    ck = takes.card_key(jr)
    out = {"clip": [], "reel": [], "title": [], "unparsed": 0, "not_checked": []}
    for c in res["cameras"]:
        for kind in ("clip", "reel", "title"):
            for g in c[kind + "_gaps"]:
                if g["open_keys"] and ck in g.get("touches_keys", ()):
                    out[kind].append({**g, "camera": c["label"]})
        out["unparsed"] += sum(1 for x in c["unparsed"]["items"] if x["job"] == job_id and c.get("family") and not c.get("off"))
        if job_id in (c.get("job_ids") or ()) and (not c.get("family") or c.get("off")):
            out["not_checked"].append({"camera": c["label"], "reason": c.get("off") or c.get("summary") or "no clip file names were recognized"})
    out["count"] = len(out["clip"]) + len(out["reel"]) + len(out["title"])
    return out


def legacy_sentences(job_id):
    """Plain sentences of the open gaps of the job's camera (the old expect.gaps() contract)."""
    j = db.one("SELECT project_id, camera_id, day_id FROM job WHERE id=?", (job_id,))
    if not j:
        return []
    res = compute(j["project_id"], j.get("camera_id"), j["day_id"])
    out = []
    for c in res["cameras"]:
        for g in c["clip_gaps"] + c["reel_gaps"] + c.get("title_gaps", []):
            if g["open_keys"]:
                out.append(g["text"])
    for x in res.get("expected_all", []):
        if x["day_id"] == j["day_id"] and x["missing"]:
            out.append("expected cards not offloaded yet today: %s" % ", ".join(sorted(x["missing"])))
    return out


def raise_alerts():
    """Housekeeping (every 20 s): an unexplained gap that has stayed open for `gap_alert_after_min` minutes after the card that made it finished raises ONE info alert (no Telegram).
    The alert resolves by itself when the clips arrive or the gap is explained. An out-of-order offload is normal, hence the wait. Cheap while the cached report is warm."""
    import time as _t
    from . import notify
    after = db.num_setting("gap_alert_after_min", 20) * 60
    now = _t.time()
    from . import visible                                          # no gap alert for a soft-deleted project (display filter, post-deploy 2026-11-09)
    for p in db.q("SELECT DISTINCT project_id FROM job WHERE state IN ('done','one_copy','attention') AND finished IS NOT NULL AND finished > ?", (_t.strftime("%Y-%m-%dT%H:%M:%S", _t.localtime(now - 3 * 86400)),)):
        pid = p["project_id"]
        if visible.project_settled(pid):
            continue                                              # deleted AND every job settled: nothing new to say; an alert that is already active stays (tagged) until it resolves itself
        res = compute(pid)
        live = set()
        for c in res["cameras"]:
            for g in c["clip_gaps"] + c["reel_gaps"] + c.get("title_gaps", []):
                if not g["open_keys"]:
                    continue
                fin = []
                for ck in g.get("touches_keys", ()):
                    r = db.one("SELECT MAX(finished) f FROM job WHERE project_id=? AND (source_uuid=? OR card_label=?)", (pid, ck, ck))
                    if r and r["f"]:
                        fin.append(r["f"])
                try:
                    t_fin = _t.mktime(_t.strptime(max(fin)[:19], "%Y-%m-%dT%H:%M:%S")) if fin else now
                except ValueError:
                    t_fin = now
                if now - t_fin < after and g.get("kind") != "title":          # a skipped card title is told at once (a late card heals it by itself and the alert resolves)
                    continue
                dd = "gaps:%s:%s" % (pid, g["id"])
                live.add(dd)
                txt = g["text"]
                if g.get("kind") == "title":                  # the bell is global: a sequence warning names its project, and it stays until a reason is entered (no timeout, no "seen")
                    pn = db.one("SELECT name FROM project WHERE id=?", (pid,))
                    txt = "%s - %s" % ((pn or {}).get("name") or "Project %s" % pid, txt)
                notify.alert("gaps_open", txt, card_key=c["label"], level="warn" if g.get("kind") == "title" else "info", dedupe=dd, project_id=pid, telegram=False)
        for a in db.q("SELECT dedupe FROM alert WHERE kind='gaps_open' AND active=1 AND dedupe LIKE ?", ("gaps:%s:%%" % pid,)):
            if a["dedupe"] not in live:
                notify.resolve(a["dedupe"])


def _gap_keys(project_id, label_norm):
    """Every key currently reported (or already explained) for this camera unit: the only keys an explanation may name."""
    res = compute(project_id)
    ok = set()
    for c in res["cameras"]:
        if c["unit"] == label_norm:
            for g in c["clip_gaps"] + c["reel_gaps"] + c.get("title_gaps", []):
                ok.update(g["keys"])
            ok.update(_key("unparsed", label_norm, x["rel"]) for x in c["unparsed"]["items"])
    for x in res.get("expected_all", []):
        ok.update(_key("card", x["day_id"], m.casefold()) for m in x["missing"])
    prev, _ = _explanations(project_id, label_norm)
    ok.update(prev)
    return ok


def explain(project_id, camera_label, scope, keys, title, who, note, via="page"):
    """Mark gaps explained (append-only gap_note row). Name and note required. -> {"ok", "id"}."""
    _writable()
    if scope == "title":
        scope = "reel"                                   # a card-title sequence break is stored as a reel note (the gap_note table's scope list is fixed and replicated)
    if scope not in ("clip", "reel", "card", "unparsed"):
        raise ValueError("unknown scope")
    if not db.one("SELECT 1 FROM project WHERE id=?", (int(project_id),)):
        raise KeyError("no such project")
    who = safetyutil.clean_name(who)
    keys = list(keys or [])
    if any(seqtitle.is_title_key(k) for k in keys):
        note = seqtitle.require_reason(note)                      # a sequence warning goes away only with a typed reason, on every route (page, door, API)
    note = safetyutil.clean_text(note, minlen=3, what="note")
    title = safetyutil.clean_text(title or "", safetyutil.TITLE_MAX, what="title")
    if not keys or len(keys) > MAX_KEYS or any((not isinstance(k, str)) or len(k) > 200 for k in keys):
        raise ValueError("Give 1 to %d gap keys of up to 200 characters." % MAX_KEYS)
    label = norm_label(camera_label)
    if label and not any(norm_label(c["label"]) == label or c["unit"] == label for c in compute(int(project_id))["cameras"]):
        raise KeyError("no such camera in this project")
    ok = _gap_keys(int(project_id), label)
    bad = [k for k in keys if k not in ok]
    if bad:
        raise ValueError("Some gaps are not reported for this camera any more; refresh the list.")
    ts, ts_utc = safetyutil.stamps()
    row = {"kind": "explain", "project_id": int(project_id), "camera_label": label, "scope": scope, "keys_json": json.dumps(keys), "title": title, "ref": None, "who": who, "note": note, "via": via, "host": safetyutil.host(), "ts": ts, "ts_utc": ts_utc}
    audit.log("gap_explained", project=int(project_id), camera=label, scope=scope, keys=len(keys), who=who, via=via, sha256=safetyutil.row_digest(row))
    gid = _insert(row)
    return {"ok": True, "id": gid}


def _writable():
    """A gap note is a safety record: only a Mac that may offload writes one (not a standby, fenced or unconfigured Mac)."""
    ro = safetyutil.read_only_reason()
    if ro:
        from .clearance import Conflict
        raise Conflict(ro)


def reopen(ref_id, who, note, via="page"):
    _writable()
    r = db.one("SELECT * FROM gap_note WHERE id=?", (int(ref_id),))
    if not r or r["kind"] != "explain":
        raise KeyError("no such explanation")
    who = safetyutil.clean_name(who)
    note = safetyutil.clean_text(note, minlen=3, what="note")
    ts, ts_utc = safetyutil.stamps()
    row = {"kind": "reopen", "project_id": r["project_id"], "camera_label": r["camera_label"], "scope": r["scope"], "keys_json": "[]", "title": r.get("title"), "ref": r["id"], "who": who, "note": note, "via": via,
           "host": safetyutil.host(), "ts": ts, "ts_utc": ts_utc}
    audit.log("gap_reopened", ref=r["id"], who=who, via=via, sha256=safetyutil.row_digest(row))
    return {"ok": True, "id": _insert(row)}


def _insert(row):
    cols = list(row)
    try:
        gid = db.run("INSERT INTO gap_note(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))), [row[c] for c in cols])
    except Exception as e:
        audit.log("gap_note_failed", error=str(e)[:200])
        raise
    bump()
    return gid
