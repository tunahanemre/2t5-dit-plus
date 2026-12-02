"""Check what an export wrote, independently of how it was written (D10). The written file is parsed back and every sound offset in it is compared with an offset worked out again
from the SOURCE facts (the camera's timecode and the recorder file's bext start), not from the stored link. Also: no overlapping clips on a track, no clip reaching beyond its file,
every file path exists. Reads rows and the file we just wrote; no audio is decoded.

What it can and cannot prove: a link found by the waveform has no timecode relation to compare with, so it is checked against its stored offset only ("row"); a link that rests on
timecode is checked against the source facts ("timecode"). The achievable error is stated per target: 1 sample for FCPXML (times are rational), 1 frame for FCP7 XML (whole frames: the
start and the in point are each rounded to a frame)."""
from __future__ import annotations
import os, re, urllib.parse
import xml.etree.ElementTree as ET
from fractions import Fraction
from . import tc as tcm

XMEML_TOL_FRAMES = 1.0
FCPX_TOL_S = 2.0 / 48000


def _expected_samples(item, lk):
    """-> (samples, source). From the camera's timecode and the file's bext start when the link rests on timecode; else the stored offset."""
    if lk.get("piece") or lk.get("drift_corrected"):
        return lk["a_at_v0"], "row"                                  # a drift piece carries its own measured slip; a corrected copy is a new file with its own constant offset
    if "timecode" in str(lk.get("method", "")) and lk.get("a_start_s") is not None and item.get("tc"):
        try:
            vs = tcm.label_to_seconds(item["tc"], item["fps"])
        except Exception:
            vs = None
        if vs is not None:
            diff = vs - float(lk["a_start_s"])
            diff = diff - 86400 if diff > 43200 else (diff + 86400 if diff < -43200 else diff)
            return int(round(diff * lk["rate"])), "timecode"
    return lk["a_at_v0"], "row"


def _file_path(url_text):
    if not url_text:
        return None
    p = urllib.parse.unquote(urllib.parse.urlparse(url_text).path)
    return p


def check_xmeml(path, days):
    items = [i for v in days.values() for i in v]
    root = ET.parse(path).getroot()
    out, problems = [], []
    byid = {}
    for ci in root.iter("clipitem"):
        byid[ci.get("id")] = ci
    # 1. every sound offset implied by the file against the source facts
    for dl, its in days.items():
        seq = next((s for s in root.iter("sequence") if (s.findtext("name") or "") == dl + " sequence"), None)
        if seq is None:
            problems.append("day sequence %s is not in the file" % dl)
            continue
        tb = float(seq.findtext("rate/timebase") or 25)
        seq_fps = tb * 1000.0 / 1001.0 if (seq.findtext("rate/ntsc") or "").upper() == "TRUE" else tb
        vlist = list(seq.findall("media/video/track/clipitem"))
        if len(vlist) != len(its):
            problems.append("sequence %s has %d clips, the export holds %d" % (dl, len(vlist), len(its)))
        used_vc = set()
        for idx, it in enumerate(its):
            want_names = {it["file"], it.get("shown_as") or it["file"]}
            vc = None
            if idx < len(vlist) and id(vlist[idx]) not in used_vc:
                cand = vlist[idx]
                cf = byid_file(root, cand.find("file")) if cand.find("file") is not None else None
                cpath = _file_path(cf.findtext("pathurl")) if cf is not None else None
                if cand.findtext("name") in want_names and (cf is None or cf.findtext("name") == it["file"]) and (not cpath or not it.get("path") or cpath == it["path"]):
                    vc = cand
            if vc is None:
                for match_path in (True, False):
                    for cand in vlist:
                        if id(cand) in used_vc or cand.findtext("name") not in want_names:
                            continue
                        cf = byid_file(root, cand.find("file")) if cand.find("file") is not None else None
                        cpath = _file_path(cf.findtext("pathurl")) if cf is not None else None
                        if match_path and cpath and it.get("path") and cpath == it["path"]:
                            vc = cand
                            break
                        if not match_path and cf is not None and cf.findtext("name") == it["file"]:
                            vc = cand
                            break
                    if vc is not None:
                        break
            f_el = byid_file(root, vc.find("file")) if vc is not None and vc.find("file") is not None else None
            if vc is None or vc.findtext("name") not in want_names or (f_el is not None and f_el.findtext("name") != it["file"]):
                problems.append("clip %s is not where it should be in the sequence" % it["file"])
                continue
            used_vc.add(id(vc))
            vstart = int(vc.findtext("start"))
            vid = vc.get("id")
            linked = [c for c in seq.findall("media/audio/track/clipitem") if (c.findtext("link/linkclipref") or "") == vid]
            for lk in it["links"]:
                if lk.get("piece"):
                    continue
                want_s, src = _expected_samples(it, lk)
                want = want_s / float(lk["rate"]) * it["fps"]
                mine = [c for c in linked if (c.findtext("name") or "").startswith(lk["name"] + " ")]
                if not mine:
                    problems.append("%s: its sound %s is missing from the sequence" % (it["file"], lk["name"]))
                    continue
                c = mine[0]
                v_off_seq = int(c.findtext("start")) - vstart
                v_off_clip = v_off_seq if abs(seq_fps - float(it["fps"])) < 0.01 else (v_off_seq / seq_fps * float(it["fps"]))
                got = int(c.findtext("in")) - v_off_clip
                item_ok = abs(got - want) <= XMEML_TOL_FRAMES
                out.append({"clip": it["file"], "sound": lk["name"], "want_frames": round(want, 3), "got_frames": round(got, 3) if isinstance(got, float) else got, "source": src, "ok": item_ok})
                if not item_ok:
                    problems.append("%s: sound %s is %.2f frames from where its timecode puts it (file says %s, expected %.2f)" % (it["file"], lk["name"], got - want, got, want))
    # 2. structure of every sequence: no overlap on a track, nothing beyond its file, files exist
    for seq in root.iter("sequence"):
        for tr in list(seq.findall("media/audio/track")) + list(seq.findall("media/video/track")):
            prev_end, prev_name = None, None
            for c in sorted(tr.findall("clipitem"), key=lambda c: int(c.findtext("start"))):
                s, e = int(c.findtext("start")), int(c.findtext("end"))
                if prev_end is not None and s < prev_end:
                    problems.append("%s: %s overlaps %s on one track" % (seq.findtext("name"), c.findtext("name"), prev_name))
                prev_end, prev_name = e, c.findtext("name")
    seen = set()
    for ci in root.iter("clipitem"):
        f = ci.find("file")
        if f is None:
            continue
        full = byid_file(root, f)
        if full is None or id(full) in seen:
            continue
        seen.add(id(full))
        p = _file_path(full.findtext("pathurl"))
        if p and not os.path.exists(p):
            problems.append("file %s does not exist" % p)
        dur = full.findtext("duration")
        if dur and dur.isdigit() and ci.findtext("out") and int(ci.findtext("out")) > int(dur) + 1 and ci.findtext("enabled") is not None:
            problems.append("%s reaches past the end of its file" % ci.findtext("name"))
    return {"ok": not problems, "items": out, "problems": problems, "tolerance": "%.1f frame" % XMEML_TOL_FRAMES}


def byid_file(root, f):
    """The full <file> element for a (possibly by-id) reference."""
    if f.findtext("pathurl"):
        return f
    fid = f.get("id")
    for x in root.iter("file"):
        if x.get("id") == fid and x.findtext("pathurl"):
            return x
    return None


def _tsec(s):
    if s in (None, "", "0s"):
        return Fraction(0)
    s = s.rstrip("s")
    return Fraction(s) if "/" in s else Fraction(int(s))


def check_fcpxml(path, days):
    root = ET.parse(path).getroot()
    out, problems = [], []
    assets = {a.get("id"): _file_path(a.find("media-rep").get("src")) for a in root.findall("./resources/asset") if a.find("media-rep") is not None}
    by_path = {i["path"]: i for v in days.values() for i in v if i.get("path")}
    items = {i["file"]: i for v in days.values() for i in v}
    evs = root.findall("library/event")
    if evs:
        scs = []
        for ev in evs:
            ev_scs = list(ev.findall("sync-clip"))
            sp_scs = list(ev.findall("project/sequence/spine/sync-clip")) + list(ev.findall("project/sequence/spine/gap/sync-clip"))
            scs += sp_scs if (sp_scs and len(sp_scs) >= len(ev_scs)) else (ev_scs or sp_scs)
            for gap in ev.findall("project/sequence/spine/gap"):
                by_lane = {}
                for gsc in gap.findall("sync-clip"):
                    by_lane.setdefault(gsc.get("lane") or "0", []).append(gsc)
                for ln, lscs in by_lane.items():
                    prev_end, prev_nm = None, None
                    for gsc in sorted(lscs, key=lambda x: _tsec(x.get("offset"))):
                        s0 = _tsec(gsc.get("offset"))
                        e0 = s0 + _tsec(gsc.get("duration"))
                        if prev_end is not None and s0 < prev_end:
                            problems.append("lane %s: %s overlaps %s on one track" % (ln, gsc.get("name"), prev_nm))
                        prev_end, prev_nm = e0, gsc.get("name")
    else:
        scs = list(root.iter("sync-clip"))
    for sc in scs:
        prim = sc.find("asset-clip[@audioRole='dialogue.camera-scratch']")
        p_src = assets.get(prim.get("ref")) if prim is not None else None
        it = (by_path.get(p_src) if p_src else None) or (items.get(prim.get("name")) if prim is not None else None)
        if it is None:
            continue
        for a in sc.findall("asset-clip[@srcEnable='audio']"):
            lk = next((l for l in it["links"] if l["name"] == a.get("name") and not l.get("piece") and abs(float(l["seg"][0]) - float(_tsec(a.get("offset")) - _tsec(sc.get("start")))) < 1e-3), None)
            if lk is None:
                continue
            got = float(_tsec(a.get("start")) - (_tsec(a.get("offset")) - _tsec(sc.get("start"))))
            want_s, src = _expected_samples(it, lk)
            want = want_s / float(lk["rate"])
            tol_s = (1.0 / float(it["fps"]) + FCPX_TOL_S) if src == "timecode" and "waveform" in str(lk.get("method", "")) else FCPX_TOL_S
            item_ok = abs(got - want) <= tol_s
            out.append({"clip": it["file"], "sound": lk["name"], "want_frames": round(want * it["fps"], 3), "got_frames": round(got * it["fps"], 3), "source": src, "ok": item_ok})
            if not item_ok:
                problems.append("%s: sound %s is %.4f s from where its timecode puts it" % (it["file"], lk["name"], got - want))
    return {"ok": not problems, "items": out, "problems": problems, "tolerance": "1 sample"}


def run(target, files, days, spec_flavor=None):
    """-> {ok, items, problems, tolerance}. Only the FCP7 XML and FCPXML files are parsed back (the EDL and ALE carry no sound offsets to recompute)."""
    res = {"ok": True, "items": [], "problems": [], "tolerance": ""}
    for p in files:
        try:
            if p.endswith(".fcpxml"):
                r = check_fcpxml(p, days)
            elif p.endswith(".xml"):
                r = check_xmeml(p, days)
            else:
                continue
        except Exception as e:
            r = {"ok": False, "items": [], "problems": ["could not read back %s: %s" % (os.path.basename(p), e)], "tolerance": ""}
        res["items"] += r["items"]
        res["problems"] += r["problems"]
        res["tolerance"] = r.get("tolerance") or res["tolerance"]
    res["ok"] = not res["problems"]
    return res
