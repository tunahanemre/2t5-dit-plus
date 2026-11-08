"""Export the synced clips to an editing system: video + the external sound aligned (every linked sound file on its own lane, sequential files end to end), the camera's scratch
audio kept but disabled/muted, scene / shot / take / notes carried as metadata. One bin (event / folder) and ONE sequence per shooting day; a sync clip per video clip inside it.

  fcpx      Final Cut Pro      FCPXML 1.10: <sync-clip> per clip (validated against Apple's DTD), sample-accurate audio offsets
  premiere  Premiere Pro       FCP7 XML (xmeml v5): bin per day, sequence per day, a disabled camera track, one track per sound channel; offsets rounded to frames
  resolve   DaVinci Resolve    the same FCP7 XML (xmeml) or FCPXML, chosen by `resolve_flavor` (default xmeml; see the report for what was really imported)
  avid      Avid Media Composer  ALE with Sound TC (and sync columns), plus an AAF when pyaaf2 is installed (linked media; not imported into Avid here)
  edl       CMX3600 EDL, V + AA events per day (the plain fallback)
Only video clips that HAVE a link are exported (the rest are listed in the warnings). Media is referenced where the verified copy is; nothing is copied or changed."""
from __future__ import annotations
import os, re, json, urllib.parse
from fractions import Fraction
import xml.etree.ElementTree as ET
from . import db, config, avsync, slate as slatem, tc as tcm, export, audit, ale, bwf

TARGETS = {"fcpx": "Final Cut Pro (FCPXML)", "premiere": "Premiere Pro (FCP7 XML)", "resolve": "DaVinci Resolve (FCP7 XML)", "avid": "Avid (ALE + AAF)", "edl": "EDL (CMX3600)"}


# ------------------------------------------------------------------------------------------------------------------------------ collect
def _path(c, m):
    cp = (m.get("copy_paths") or {})
    return cp.get("A") or next(iter(cp.values()), None) or avsync.media_path(c["job_id"], c["rel"]) or m.get("source_path") or c["rel"]


def collect(scope):
    """-> ({day label: [item]}, skipped names, meta). item = one synced video clip with its sound links, times in frames of the clip's own rate."""
    jobs, label = export.scope_jobs(scope)
    only = None
    if scope.get("kind") == "clip":
        only = {(int(c["job_id"]), c["rel"]) for c in scope.get("clips") or []}
    eff = avsync.effective_all()
    clips = {c["key"]: c for c in avsync.load_clips()}
    days, skipped, unpaired = {}, [], []
    for k, c in sorted(clips.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        if c["kind"] != "video" or c["job_id"] not in jobs or (only is not None and k not in only):
            continue
        e = eff.get(k) or {"links": []}
        if not e["links"]:
            if scope.get("only_paired"):
                skipped.append(c["name"])
                continue
            unpaired.append(c["name"])                                  # no recorder sound: goes out with its own camera audio, switched on
        m, t = c["m"], c["m"].get("technical") or {}
        fps = float(t.get("fps") or config.DEFAULTS["fps_standard"])
        label_tc = slatem.get(m, "tc") or t.get("timecode") or "00:00:00:00"
        drop = tcm.is_drop(label_tc)
        dur = float(t.get("duration") or 0)
        links = []
        for lk in sorted(e["links"], key=lambda l: (l.get("lane", 1), l.get("seq", 1))):
            ac = clips.get((lk["ajob"], lk["arel"]))
            if not ac:
                continue
            s = ac["m"].get("sound") or {}
            links.append({**lk, "path": _path(ac, ac["m"]), "name": ac["name"], "channels": s.get("channels") or 1, "bits": s.get("bits") or 24, "rate": s.get("rate") or lk["rate"],
                          "a_dur": float(s.get("duration") or 0), "a_start_s": s.get("start_seconds"), "track_names": s.get("track_names") or [], "ixml": s.get("ixml") or {},
                          "tape": (s.get("ixml") or {}).get("tape"), "job_id": ac["job_id"], "rel": ac["rel"]})
        ix = (links[0].get("ixml") or {}) if links else {}
        item = {"key": k, "name": os.path.splitext(c["name"])[0], "file": c["name"], "path": _path(c, m), "fps": fps, "w": t.get("width"), "h": t.get("height"), "dur": dur,
                "dur_frames": int(round(dur * fps)), "tc": label_tc, "drop": drop, "tc_frames": tcm.label_to_frames(label_tc, fps, drop) or 0, "has_audio": bool(t.get("audio")),
                "audio_ch": int(t.get("audio_channels") or 1), "audio_rate": int(t.get("audio_rate") or 48000),
                "scene": slatem.get(m, "scene") or ix.get("scene") or "", "shot": slatem.get(m, "shot") or "", "take": slatem.get(m, "take") or ix.get("take") or "",
                "notes": "; ".join(x for x in (slatem.get(m, "caption"), slatem.get(m, "comment"), ix.get("note")) if x), "circled": slatem.circled(m, ix.get("circled")),
                "camera": (m.get("camera") or {}).get("label") or "", "roll": m.get("roll") or "", "reel": t.get("reel") or "", "tape": ix.get("tape") or "", "links": links,
                "card": c["card"], "day": c["day_date"]}
        d = db.one("SELECT sd.n, sd.date FROM job j JOIN shoot_day sd ON sd.id=j.day_id WHERE j.id=?", (c["job_id"],))
        item["day_label"] = "D%02d %s" % (d["n"], d["date"]) if d else "Day"
        days.setdefault(item["day_label"], []).append(item)
    for v in days.values():
        v.sort(key=lambda i: (i["card"] or "", i["camera"], i["tc_frames"], i["name"]))
    return days, skipped, {"label": label, "unpaired": unpaired}


def sound_tc_label(item, lk):
    """Timecode of the sound at the clip's first frame, written at the clip's frame rate: the 'Sound TC' Avid wants."""
    if lk.get("a_start_s") is None:
        return ""
    sec = lk["a_start_s"] + lk["a_at_v0"] / lk["rate"]
    return tcm.seconds_to_label(max(sec, 0), item["fps"], item["drop"])


# ------------------------------------------------------------------------------------------------------------------------------ FCPXML
def _fd(fps):
    f = tcm.exact(fps)
    for k, (n, d) in tcm.NTSC.items():
        if abs(float(fps) - k) < 0.02:
            return Fraction(d, n)
    return Fraction(1, int(round(f)))


def _t(fr):
    fr = Fraction(fr)
    return "0s" if fr == 0 else ("%ds" % fr.numerator if fr.denominator == 1 else "%d/%ds" % (fr.numerator, fr.denominator))


def _url(p):
    return "file://" + urllib.parse.quote(p, safe="/")


def _md(parent, key, value):
    if value not in (None, ""):
        ET.SubElement(parent, "md", key=key, value=str(value))


def fcpxml(days, title="2T5 DIT+"):
    root = ET.Element("fcpxml", version="1.10")
    res = ET.SubElement(root, "resources")
    fmt_ids, assets, n = {}, {}, [0]

    def rid():
        n[0] += 1
        return "r%d" % n[0]

    def fmt(i):
        k = (i["fps"], i["w"], i["h"])
        if k not in fmt_ids:
            fid = rid()
            fmt_ids[k] = fid
            ET.SubElement(res, "format", id=fid, name="FFVideoFormat%sp%s" % (i["h"], re.sub(r"\D", "", str(round(i["fps"] * 100)))), frameDuration=_t(_fd(i["fps"])), width=str(i["w"] or 1920), height=str(i["h"] or 1080))
        return fmt_ids[k]

    def asset_v(i):
        if i["path"] not in assets:
            aid = rid()
            assets[i["path"]] = aid
            a = ET.SubElement(res, "asset", id=aid, name=i["file"], start=_t(Fraction(i["tc_frames"]) * _fd(i["fps"])), duration=_t(Fraction(i["dur_frames"]) * _fd(i["fps"])),
                              hasVideo="1", format=fmt(i), hasAudio="1" if i["has_audio"] else "0", audioSources="1" if i["has_audio"] else "0", audioChannels=str(i["audio_ch"]), audioRate=str(i["audio_rate"]))
            ET.SubElement(a, "media-rep", kind="original-media", src=_url(i["path"]))
        return assets[i["path"]]

    def asset_a(lk):
        if lk["path"] not in assets:
            aid = rid()
            assets[lk["path"]] = aid
            a = ET.SubElement(res, "asset", id=aid, name=lk["name"], start="0s", duration=_t(Fraction(int(round(lk["a_dur"] * lk["rate"])), lk["rate"])), hasAudio="1", audioSources="1",
                              audioChannels=str(lk["channels"]), audioRate=str(lk["rate"]))
            ET.SubElement(a, "media-rep", kind="original-media", src=_url(lk["path"]))
        return assets[lk["path"]]

    def meta_of(parent, i):
        mdp = ET.SubElement(parent, "metadata")
        _md(mdp, "com.apple.proapps.studio.scene", i["scene"])
        _md(mdp, "com.apple.proapps.studio.shot", i["shot"])
        _md(mdp, "com.apple.proapps.studio.reel", i["roll"] or i["reel"])
        _md(mdp, "com.apple.proapps.studio.cameraName", i["camera"])
        _md(mdp, "com.apple.proapps.studio.take", i["take"])
        _md(mdp, "com.apple.proapps.studio.circled", "1" if i["circled"] else None)

    def note_of(i):
        return " · ".join(x for x in (("Scene " + i["scene"]) if i["scene"] else "", ("Shot " + i["shot"]) if i["shot"] else "", ("Take " + i["take"]) if i["take"] else "", "CIRCLED" if i["circled"] else "", i["notes"]) if x)

    def sync_clip(parent, i, offset_fr):
        fd = _fd(i["fps"])
        start = Fraction(i["tc_frames"]) * fd
        sc = ET.SubElement(parent, "sync-clip", name=i["name"], offset=_t(Fraction(offset_fr) * fd), start=_t(start), duration=_t(Fraction(i["dur_frames"]) * fd), tcStart=_t(start),
                           tcFormat="DF" if i["drop"] else "NDF")
        nt = note_of(i)
        if nt:
            ET.SubElement(sc, "note").text = nt
        ac = ET.SubElement(sc, "asset-clip", ref=asset_v(i), name=i["file"], offset=_t(start), start=_t(start), duration=_t(Fraction(i["dur_frames"]) * fd), tcStart=_t(start),
                           tcFormat="DF" if i["drop"] else "NDF", audioRole="dialogue.camera-scratch")
        if i["has_audio"]:
            for ch in range(1, i["audio_ch"] + 1):                                        # the camera's scratch audio: kept, switched off
                ET.SubElement(ac, "audio-channel-source", srcCh=str(ch), role="dialogue.camera-scratch", active="0", enabled="0")
        for lk in i["links"]:
            lo, hi = lk["seg"]
            src_in = lo + lk["a_at_v0"] / lk["rate"]
            fa = Fraction(round(src_in * lk["rate"]), lk["rate"])
            ET.SubElement(sc, "asset-clip", ref=asset_a(lk), name=lk["name"], lane=str(-lk.get("lane", 1)), offset=_t(start + Fraction(round(lo * lk["rate"]), lk["rate"])),
                          start=_t(fa), duration=_t(Fraction(round((hi - lo) * lk["rate"]), lk["rate"])), srcEnable="audio", audioRole="dialogue.lane%d" % lk.get("lane", 1))
        meta_of(sc, i)
        return sc

    lib = ET.SubElement(root, "library")
    for dl, items in days.items():
        ev = ET.SubElement(lib, "event", name=dl)
        for i in items:                                                                      # the bin: every synced clip
            sync_clip(ev, i, 0)
        proj = ET.SubElement(ev, "project", name=dl + " sequence")
        first = items[0]
        tot = sum(i["dur_frames"] for i in items)
        seq = ET.SubElement(proj, "sequence", format=fmt(first), duration=_t(Fraction(tot) * _fd(first["fps"])), tcStart="0s", tcFormat="DF" if first["drop"] else "NDF", audioLayout="stereo", audioRate="48k")
        sp = ET.SubElement(seq, "spine")
        pos = 0
        for i in items:
            sync_clip(sp, i, pos)
            pos += i["dur_frames"]
    return _xml(root, '<!DOCTYPE fcpxml>')


def _xml(root, doctype=""):
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' + (doctype + "\n" if doctype else "") + body + "\n").encode("utf-8")


# ------------------------------------------------------------------------------------------------------------------------------ xmeml (Premiere, Resolve)
def _rate(parent, fps):
    r = ET.SubElement(parent, "rate")
    ET.SubElement(r, "timebase").text = str(tcm.nominal(fps))
    ET.SubElement(r, "ntsc").text = "TRUE" if tcm.is_ntsc(fps) else "FALSE"


def _tcel(parent, fps, label, drop, frames):
    t = ET.SubElement(parent, "timecode")
    _rate(t, fps)
    ET.SubElement(t, "string").text = label
    ET.SubElement(t, "frame").text = str(frames)
    ET.SubElement(t, "displayformat").text = "DF" if drop else "NDF"


def xmeml(days, title="2T5 DIT+"):
    root = ET.Element("xmeml", version="5")
    prj = ET.SubElement(root, "project")
    ET.SubElement(prj, "name").text = title
    kids = ET.SubElement(prj, "children")
    fids = {}

    def file_el(parent, key, name, path, fps, kind, **kw):
        """First use: the whole <file>; later uses: a reference by id (the FCP7 convention)."""
        if key in fids:
            ET.SubElement(parent, "file", id=fids[key])
            return
        fids[key] = "file-%d" % (len(fids) + 1)
        f = ET.SubElement(parent, "file", id=fids[key])
        ET.SubElement(f, "name").text = name
        ET.SubElement(f, "pathurl").text = _url(path)
        _rate(f, fps)
        ET.SubElement(f, "duration").text = str(kw["frames"])
        if kw.get("tc"):
            tcf = tcm.label_to_frames(kw["tc"], fps, kw.get("drop", False))          # the frame number always agrees with the string
            _tcel(f, fps, kw["tc"], kw.get("drop", False), tcf if tcf is not None else kw.get("tcf", 0))
        m = ET.SubElement(f, "media")
        if kind == "video":
            v = ET.SubElement(ET.SubElement(m, "video"), "samplecharacteristics")
            _rate(v, fps)
            ET.SubElement(v, "width").text = str(kw.get("w") or 1920)
            ET.SubElement(v, "height").text = str(kw.get("h") or 1080)
        if kw.get("channels"):
            a = ET.SubElement(m, "audio")
            sc = ET.SubElement(a, "samplecharacteristics")
            ET.SubElement(sc, "depth").text = str(kw.get("bits") or 16)
            ET.SubElement(sc, "samplerate").text = str(kw.get("rate") or 48000)
            ET.SubElement(a, "channelcount").text = str(kw["channels"])

    def logging(ci, i):
        li = ET.SubElement(ci, "logginginfo")
        ET.SubElement(li, "scene").text = i["scene"]
        ET.SubElement(li, "shottake").text = "%s%s" % (i["shot"], ("/" + i["take"]) if i["take"] else "") if (i["shot"] or i["take"]) else ""
        ET.SubElement(li, "lognote").text = i["notes"]
        ET.SubElement(li, "good").text = "TRUE" if i["circled"] else "FALSE"
        cm = ET.SubElement(ci, "comments")
        ET.SubElement(cm, "mastercomment1").text = i["camera"]
        ET.SubElement(cm, "mastercomment2").text = "Scene %s Take %s" % (i["scene"], i["take"])

    for dl, items in days.items():
        fps = items[0]["fps"]
        # master clips in the day's bin (video file with its own camera audio)
        bin_ = ET.SubElement(kids, "bin")
        ET.SubElement(bin_, "name").text = dl
        bk = ET.SubElement(bin_, "children")
        sq = ET.SubElement(kids, "sequence", id="seq-%s" % re.sub(r"\W", "", dl))
        ET.SubElement(sq, "name").text = dl + " sequence"
        tot = sum(i["dur_frames"] for i in items)
        ET.SubElement(sq, "duration").text = str(tot)
        _rate(sq, fps)
        _tcel(sq, fps, "00:00:00:00", bool(items[0]["drop"]) and tcm.nominal(fps) in (30, 60), 0)
        media = ET.SubElement(sq, "media")
        vid = ET.SubElement(media, "video")
        vf = ET.SubElement(ET.SubElement(vid, "format"), "samplecharacteristics")
        _rate(vf, fps)
        ET.SubElement(vf, "width").text = str(items[0]["w"] or 1920)
        ET.SubElement(vf, "height").text = str(items[0]["h"] or 1080)
        vtr = ET.SubElement(vid, "track")
        aud = ET.SubElement(media, "audio")
        ET.SubElement(aud, "numOutputChannels").text = "2"
        ET.SubElement(ET.SubElement(aud, "format"), "samplecharacteristics").append(_leaf("depth", "24"))
        # audio track plan: track 1 = the camera scratch (disabled), then lane channels
        lane_ch = {}
        for i in items:
            for lk in i["links"]:
                lane_ch[lk.get("lane", 1)] = max(lane_ch.get(lk.get("lane", 1), 0), lk["channels"])
        base, nxt = {}, 2
        for lane in sorted(lane_ch):
            base[lane] = nxt
            nxt += lane_ch[lane]
        tracks = [ET.SubElement(aud, "track") for _ in range(nxt - 1)]
        tracks[0].set("MZ.TrackTargeted", "0")
        pos = 0
        cid = [0]
        for idx, i in enumerate(items):
            d = i["dur_frames"]
            cid[0] += 1
            vclip = ET.SubElement(vtr, "clipitem", id="clipitem-%d" % cid[0])
            ET.SubElement(vclip, "name").text = i["file"]
            ET.SubElement(vclip, "enabled").text = "TRUE"
            ET.SubElement(vclip, "duration").text = str(d)
            _rate(vclip, i["fps"])
            ET.SubElement(vclip, "start").text = str(pos)
            ET.SubElement(vclip, "end").text = str(pos + d)
            ET.SubElement(vclip, "in").text = "0"
            ET.SubElement(vclip, "out").text = str(d)
            file_el(vclip, "v:" + i["path"], i["file"], i["path"], i["fps"], "video", frames=d, tc=i["tc"], drop=i["drop"], tcf=i["tc_frames"], w=i["w"], h=i["h"],
                    channels=i["audio_ch"] if i["has_audio"] else 0, bits=16, rate=i["audio_rate"])
            logging(vclip, i)
            vid_cid = cid[0]
            if i["has_audio"]:                                                                # the camera scratch audio, kept but disabled
                cid[0] += 1
                sc = ET.SubElement(tracks[0], "clipitem", id="clipitem-%d" % cid[0])
                ET.SubElement(sc, "name").text = i["file"] + " (camera scratch)"
                ET.SubElement(sc, "enabled").text = "FALSE"
                ET.SubElement(sc, "duration").text = str(d)
                _rate(sc, i["fps"])
                for tag, v in (("start", pos), ("end", pos + d), ("in", 0), ("out", d)):
                    ET.SubElement(sc, tag).text = str(v)
                file_el(sc, "v:" + i["path"], i["file"], i["path"], i["fps"], "video", frames=d)
                st = ET.SubElement(sc, "sourcetrack")
                ET.SubElement(st, "mediatype").text = "audio"
                ET.SubElement(st, "trackindex").text = "1"
            for lk in i["links"]:
                lo, hi = lk["seg"]
                s0 = pos + int(round(lo * i["fps"]))
                n = max(1, int(round((hi - lo) * i["fps"])))
                src_in = int(round((lo + lk["a_at_v0"] / lk["rate"]) * i["fps"]))
                afr = int(round(lk["a_dur"] * i["fps"]))
                for ch in range(1, lk["channels"] + 1):
                    cid[0] += 1
                    ci = ET.SubElement(tracks[base[lk.get("lane", 1)] - 1 + ch - 1], "clipitem", id="clipitem-%d" % cid[0])
                    nm = lk["track_names"][ch - 1] if len(lk["track_names"]) >= ch else "Tr%d" % ch
                    ET.SubElement(ci, "name").text = "%s %s" % (lk["name"], nm)
                    ET.SubElement(ci, "enabled").text = "TRUE"
                    ET.SubElement(ci, "duration").text = str(afr)
                    _rate(ci, i["fps"])
                    for tag, v in (("start", s0), ("end", s0 + n), ("in", src_in), ("out", src_in + n)):
                        ET.SubElement(ci, tag).text = str(v)
                    file_el(ci, "a:" + lk["path"], lk["name"], lk["path"], i["fps"], "audio", frames=afr, tc=sound_tc_label(i, {**lk, "a_at_v0": 0}) or None, drop=i["drop"], tcf=0,
                            channels=lk["channels"], bits=lk["bits"], rate=lk["rate"])
                    st = ET.SubElement(ci, "sourcetrack")
                    ET.SubElement(st, "mediatype").text = "audio"
                    ET.SubElement(st, "trackindex").text = str(ch)
                    lg = ET.SubElement(ci, "link")
                    ET.SubElement(lg, "linkclipref").text = "clipitem-%d" % vid_cid
                    ET.SubElement(lg, "mediatype").text = "video"
                    ET.SubElement(lg, "trackindex").text = "1"
                    ET.SubElement(lg, "clipindex").text = str(idx + 1)
            pos += d
    return _xml(root, "<!DOCTYPE xmeml>")


def _leaf(tag, text):
    e = ET.Element(tag)
    e.text = text
    return e


# ------------------------------------------------------------------------------------------------------------------------------ EDL
def edl(days, title="2T5 DIT+"):
    out = ["TITLE: %s" % re.sub(r"[^\w .-]", "_", title)]          # one TITLE per file; the days follow one another on the record side with continuing event numbers
    n, pos = 0, 0
    for dl, items in days.items():
        fps = items[0]["fps"]
        drop = items[0]["drop"]
        out += ["FCM: %s" % ("DROP FRAME" if drop else "NON-DROP FRAME"), "* DAY: %s" % dl, ""]
        hour = tcm.label_to_frames("01:00:00:00", fps, drop)                                                                       # record side starts at 01:00:00:00
        for i in items:
            d = i["dur_frames"]
            rec_in, rec_out = tcm.frames_to_label(hour + pos, fps, drop), tcm.frames_to_label(hour + pos + d, fps, drop)
            src_in, src_out = tcm.frames_to_label(i["tc_frames"], fps, drop), tcm.frames_to_label(i["tc_frames"] + d, fps, drop)
            reel = re.sub(r"[^A-Z0-9]", "", (i["reel"] or i["roll"] or i["name"]).upper())[:8] or "AX"
            n += 1
            out += ["%03d  %-8s V     C        %s %s %s %s" % (n, reel, src_in, src_out, rec_in, rec_out), "* FROM CLIP NAME: %s" % i["file"],
                    "* SCENE %s SHOT %s TAKE %s%s" % (i["scene"], i["shot"], i["take"], " CIRCLED" if i["circled"] else ""), ("* NOTES: " + i["notes"]) if i["notes"] else "* CAMERA: %s" % i["camera"], ""]
            for lk in i["links"]:
                lo, hi = lk["seg"]
                a0 = (lk.get("a_start_s") or 0) + lo + lk["a_at_v0"] / lk["rate"]
                a1 = a0 + (hi - lo)
                s_in, s_out = tcm.seconds_to_label(a0, fps, drop), tcm.seconds_to_label(a1, fps, drop)
                r0, r1 = tcm.frames_to_label(hour + pos + int(round(lo * fps)), fps, drop), tcm.frames_to_label(hour + pos + int(round(hi * fps)), fps, drop)
                n += 1
                out += ["%03d  %-8s AA    C        %s %s %s %s" % (n, (re.sub(r"[^A-Z0-9]", "", (lk.get("tape") or lk["name"]).upper())[:8] or "SND"), s_in, s_out, r0, r1),
                        "* FROM CLIP NAME: %s" % lk["name"], "* SOUND LANE %d (%s), SYNC %s, OFFSET %.2f FRAMES" % (lk.get("lane", 1), lk.get("recorder", ""), lk.get("method"), lk.get("offset_frames", 0)), ""]
            pos += d
    return ("\n".join(out) + "\n").encode("utf-8")


# ------------------------------------------------------------------------------------------------------------------------------ AAF (best effort, pyaaf2)
def aaf(days, path):
    """A linked-media AAF (composition with a video slot and one audio slot per sound channel, source clips pointing at the files by URL). pyaaf2 only; returns True/False."""
    try:
        import aaf2
    except ImportError:
        return False
    with aaf2.open(path, "w") as f:
        for dl, items in days.items():
            fps = items[0]["fps"]
            rate = Fraction(tcm.exact(fps)).limit_denominator(1001)
            comp = f.create.CompositionMob(dl + " sequence")
            f.content.mobs.append(comp)
            vslot = comp.create_picture_slot(rate)
            vseq = f.create.Sequence(media_kind="picture")
            vslot.segment = vseq
            aslots = {}
            pos = 0
            for i in items:
                mm = f.create.MasterMob(i["name"])
                sm = f.create.SourceMob(i["file"])
                f.content.mobs.append(mm)
                f.content.mobs.append(sm)
                desc = f.create.ImportDescriptor()
                loc = f.create.NetworkLocator()
                loc["URLString"].value = _url(i["path"])
                desc["Locator"].append(loc)
                sm.descriptor = desc
                sm.create_picture_slot(rate)
                sm.slots[0].segment.length = i["dur_frames"]
                ms = mm.create_picture_slot(rate)
                ms.segment = f.create.SourceClip(media_kind="picture", length=i["dur_frames"], start=0, mob_id=sm.mob_id, slot_id=sm.slots[0].slot_id)
                vseq.components.append(f.create.SourceClip(media_kind="picture", length=i["dur_frames"], start=0, mob_id=mm.mob_id, slot_id=ms.slot_id))
                for lk in i["links"]:
                    for ch in range(1, lk["channels"] + 1):
                        key = (lk.get("lane", 1), ch)
                        if key not in aslots:
                            sl = comp.create_sound_slot(rate)
                            seq = f.create.Sequence(media_kind="sound")
                            sl.segment = seq
                            aslots[key] = (seq, 0)
                        seq, filled = aslots[key]
                        lo, hi = lk["seg"]
                        start_f = pos + int(round(lo * fps))
                        if start_f > filled:
                            seq.components.append(f.create.Filler("sound", start_f - filled))
                        n = max(1, int(round((hi - lo) * fps)))
                        smob = f.create.SourceMob(lk["name"])
                        f.content.mobs.append(smob)
                        d2 = f.create.ImportDescriptor()
                        l2 = f.create.NetworkLocator()
                        l2["URLString"].value = _url(lk["path"])
                        d2["Locator"].append(l2)
                        smob.descriptor = d2
                        smob.create_sound_slot(rate)
                        smob.slots[0].segment.length = int(round(lk["a_dur"] * fps))
                        src_in = int(round((lo + lk["a_at_v0"] / lk["rate"]) * fps))
                        seq.components.append(f.create.SourceClip(media_kind="sound", length=n, start=max(0, src_in), mob_id=smob.mob_id, slot_id=smob.slots[0].slot_id))
                        aslots[key] = (seq, start_f + n)
                pos += i["dur_frames"]
    return True


# ------------------------------------------------------------------------------------------------------------------------------ run
def run(spec):
    """spec: {target, scope{kind,id|clips}, folder?, resolve_flavor?} -> {files, warnings, folder}. Never overwrites (-2, -3 ...), same folder rules as the other exports."""
    target = spec.get("target")
    if target not in TARGETS:
        raise ValueError("target must be one of: " + ", ".join(TARGETS))
    folder = spec.get("folder") or export.remembered_folder()
    if not spec.get("folder") and not os.path.isdir(folder):
        config.makedirs(folder)
    why = export.folder_ok(folder)
    if why:
        raise ValueError(why)
    days, skipped, info = collect(spec["scope"])
    if not days:
        raise ValueError("no synced clips in that scope yet" + (" (%d video clip(s) have no sound linked)" % len(skipped) if skipped else ""))
    warns = []
    if skipped:
        warns.append("%d video clip(s) are not in the export because no sound is linked yet: %s" % (len(skipped), ", ".join(skipped[:6])))
    if info.get("unpaired"):
        warns.append("%d video clip(s) have no recorder sound linked and go out with their own camera audio: %s" % (len(info["unpaired"]), ", ".join(info["unpaired"][:6])))
    rates = {i["fps"] for v in days.values() for i in v}
    if len(rates) > 1:
        warns.append("clips have different frame rates (%s): each day's sequence uses the rate of its first clip" % ", ".join(sorted(str(r) for r in rates)))
    unproven = [i["name"] for v in days.values() for i in v for lk in i["links"] if lk.get("no_evidence")]
    if unproven:
        warns.append("%d clip(s) were paired by hand with no proof of the offset (set to 0, check by ear): %s" % (len(unproven), ", ".join(unproven[:5])))
    low = [i["name"] for v in days.values() for i in v for lk in i["links"] if lk.get("confidence", 1) < 0.7 and not lk.get("no_evidence")]
    if low:
        warns.append("%d clip(s) have a sound link with confidence below 0.7: %s" % (len(low), ", ".join(low[:5])))
    drift = [i["name"] for v in days.values() for i in v for lk in i["links"] if lk.get("drift_flag")]
    if drift:
        warns.append("drift over 1 frame on: %s (the offset is exact at the start of the clip only)" % ", ".join(drift[:5]))
    stem = re.sub(r"[^\w .,()+-]+", "_", info["label"]).strip(" .") or "export"
    files = []
    if target == "fcpx":
        files.append(export._write(folder, "%s - Final Cut Pro.fcpxml" % stem, fcpxml(days)))
    elif target in ("premiere", "resolve"):
        if target == "resolve" and spec.get("resolve_flavor") == "fcpxml":
            files.append(export._write(folder, "%s - Resolve.fcpxml" % stem, fcpxml(days)))
        else:
            files.append(export._write(folder, "%s - %s.xml" % (stem, "Premiere" if target == "premiere" else "Resolve"), xmeml(days)))
        warns.append("FCP7 XML carries whole frames: a sub-frame sound offset is rounded to the nearest frame (the Final Cut Pro export keeps the exact sample)")
    elif target == "edl":
        files.append(export._write(folder, "%s.edl" % stem, edl(days)))
        warns.append("EDL: video plus the first two channels of each sound lane as AA events, offsets rounded to frames")
    elif target == "avid":
        data, w = ale.build(export.scope_jobs(spec["scope"])[0], {"groups": ["general", "slate", "format", "user", "audio", "file", "sync", "sound", "production"], "match": "source_file",
                                                                    **({"only": {int(k): set(v) for k, v in (_only(spec["scope"]) or {}).items()}} if spec["scope"].get("kind") == "clip" else {})})
        files.append(export._write(folder, "%s.ale" % stem, data))
        warns += w
        try:
            import aaf2  # noqa: F401
        except ImportError:
            warns.append("AAF was not made: pyaaf2 is not installed")
        else:
            target_p = export._write(folder, "%s.aaf" % stem, b"")          # a free name in the folder; pyaaf2 then fills it (the package never deletes anything)
            try:
                aaf(days, target_p)
                files.append(target_p)
                warns.append("AAF: linked media written with pyaaf2; it has NOT been imported into Avid Media Composer, so treat it as untested until it is")
            except Exception as e:
                warns.append("AAF could not be written (%s); the unfinished file %s was left, remove it by hand" % (e, os.path.basename(target_p)))
    audit.log("nle_export", target=target, scope=spec["scope"], files=files)
    return {"files": files, "warnings": warns, "folder": folder, "clips": sum(len(v) for v in days.values()), "days": list(days)}


def _only(scope):
    o = {}
    for c in scope.get("clips") or []:
        o.setdefault(int(c["job_id"]), []).append(c["rel"])
    return o
