"""WAV / BWF / RF64 reader for field recorders: format, BWF `bext` (originator, date, time_reference = start timecode in samples since midnight), iXML
(project, scene, take, tape, note, circled, wild track, track names, timecode rate and flags, file UID) and a sanity verdict (truncated, unfinalized, corrupt).
Standard library only; it reads the chunk headers and the two metadata chunks, never the audio, so it is cheap on a 4 GB poly file. Nothing is guessed:
a missing field stays None."""
from __future__ import annotations
import os, re, struct
import xml.etree.ElementTree as ET

MAKERS = [("sound devices", "Sound Devices"), ("sdevices", "Sound Devices"), ("zoom", "Zoom"), ("tascam", "Tascam"), ("zaxcom", "Zaxcom"), ("nagra", "Nagra"), ("aaton", "Aaton"),
          ("fostex", "Fostex"), ("roland", "Roland"), ("marantz", "Marantz"), ("sony", "Sony"), ("deity", "Deity"), ("shure", "Shure"), ("sennheiser", "Sennheiser"),
          ("rode", "Rode"), ("rme", "RME"), ("sonosax", "Sonosax"), ("cantar", "Aaton"), ("h6", "Zoom"), ("f8", "Zoom"), ("f6", "Zoom")]
ROOM = re.compile(r"\b(room\s*tone|roomtone|presence|atmos?|buzz\s*track)\b", re.I)
WILD = re.compile(r"\b(wild(\s*track)?|wt|w/t|ws)\b", re.I)
FALSE = re.compile(r"\bfalse\s*start\b|\bfs\b", re.I)
NOGOOD = re.compile(r"\bno\s*good\b|\bng\b", re.I)
MAX_META = 8 * 1024 * 1024
MAX_CHANNELS = 256                      # a header that claims more channels than any recorder has is refused


def _txt(b):
    return b.split(b"\0", 1)[0].decode("utf-8", "replace").strip()


def _truthy(v):
    return str(v or "").strip().upper() in ("TRUE", "YES", "1", "Y")


def parse_ixml(text):
    """iXML string -> dict (all keys optional). Tolerant: recorders pad with NULs or put junk after the closing tag."""
    text = text.replace("\0", "").strip()
    end = text.rfind("</BWFXML>")
    if end >= 0:
        text = text[:end + 9]
    i = text.find("<")
    text = text[i:] if i > 0 else text
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError:
        try:
            root = ET.fromstring(re.sub(r"[^\x09\x0a\x0d\x20-\x7e -￿]", "", text).encode("utf-8"))
        except ET.ParseError:
            return {"parse_error": True}

    def g(path):
        e = root.find(path)
        return (e.text or "").strip() if e is not None and e.text else None
    out = {"project": g("PROJECT"), "scene": g("SCENE"), "take": g("TAKE"), "tape": g("TAPE"), "note": g("NOTE"), "circled": _truthy(g("CIRCLED")),
           "wild_track": _truthy(g("WILD_TRACK")), "false_start": _truthy(g("FALSE_START")), "no_good": _truthy(g("NO_GOOD")), "file_uid": g("FILE_UID"),
           "ubits": g("UBITS"), "user": {}}
    sp = {k: g("SPEED/" + k) for k in ("NOTE", "MASTER_SPEED", "CURRENT_SPEED", "TIMECODE_RATE", "TIMECODE_FLAG", "FILE_SAMPLE_RATE", "AUDIO_BIT_DEPTH", "DIGITIZER_SAMPLE_RATE",
                                       "TIMESTAMP_SAMPLE_RATE", "TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI", "TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO")}
    ts = None
    try:
        if sp["TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO"] is not None:
            ts = (int(sp["TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI"] or 0) << 32) | int(sp["TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO"])
    except ValueError:
        ts = None
    out["timestamp_samples"] = ts
    out["timestamp_rate"] = int(sp["TIMESTAMP_SAMPLE_RATE"]) if str(sp["TIMESTAMP_SAMPLE_RATE"] or "").isdigit() else None
    out["tc_flag"] = sp["TIMECODE_FLAG"]
    out["tc_rate_text"] = sp["TIMECODE_RATE"]                         # '25/1' or '24000/1001'
    out["tc_fps"] = _rate_text(sp["TIMECODE_RATE"])
    out["speed_note"] = sp["NOTE"]
    out["file_sample_rate"] = int(sp["FILE_SAMPLE_RATE"]) if str(sp["FILE_SAMPLE_RATE"] or "").isdigit() else None
    out["master_speed"], out["current_speed"] = sp["MASTER_SPEED"], sp["CURRENT_SPEED"]
    fs = {k: g("FILE_SET/" + t) for k, t in (("family_uid", "FAMILY_UID"), ("family_name", "FAMILY_NAME"), ("total", "TOTAL_FILES"), ("index", "FILE_SET_INDEX"))}
    out["file_set"] = fs if any(fs.values()) else None                 # a recorder that writes one mono file per mic names the set here (EBU iXML FILE_SET); not every recorder does
    tr = []
    for t in root.findall("TRACK_LIST/TRACK"):
        idx = (t.findtext("CHANNEL_INDEX") or t.findtext("INTERLEAVE_INDEX") or "").strip()
        tr.append({"ch": int(idx) if idx.isdigit() else len(tr) + 1, "name": (t.findtext("NAME") or "").strip(), "function": (t.findtext("FUNCTION") or "").strip()})
    out["tracks"] = tr
    u = root.find("USER")
    if u is not None:
        for e in u:
            out["user"][e.tag] = (e.text or "").strip()
    h = root.find("HISTORY")
    out["original_filename"] = (h.findtext("ORIGINAL_FILENAME") or "").strip() if h is not None else None
    return out


def _rate_text(s):
    if not s:
        return None
    try:
        if "/" in s:
            a, b = s.split("/")
            return float(a) / float(b)
        return float(s)
    except (ValueError, ZeroDivisionError):
        return None


def flags_from(ix, note=None):
    """wild / room tone / false start / no good / circled from the iXML flags AND the words in the note (recorders differ on which they set)."""
    n = " ".join(x for x in ((ix or {}).get("note"), (ix or {}).get("speed_note"), note) if x)       # never the scene name: scenes called WS / FS / NG are real shot names
    return {"wild": bool((ix or {}).get("wild_track")) or bool(WILD.search(n)), "roomtone": bool(ROOM.search(n)), "falsestart": bool((ix or {}).get("false_start")) or bool(FALSE.search(n)),
            "nogood": bool((ix or {}).get("no_good")) or bool(NOGOOD.search(n)), "circled": bool((ix or {}).get("circled"))}


def recorder(bx, ix):
    """{make, model, serial, unit_id, originator} from bext originator / iXML. The serial is only reported when a field says so; originator_reference is kept as `unit_id`."""
    orig = (bx or {}).get("originator") or ""
    make = model = None
    low = orig.lower()
    for key, name in MAKERS:
        if low.startswith(key) or (" " + key) in (" " + low):
            make = name
            rest = re.sub(r"^\W*" + re.escape(key) + r"\W*", "", orig, flags=re.I).strip() if low.startswith(key) else orig
            model = rest or None
            break
    if make is None and orig:
        parts = orig.split(None, 1)
        make, model = parts[0], (parts[1] if len(parts) > 1 else None)
    user = {k.upper(): v for k, v in ((ix or {}).get("user") or {}).items()}
    serial = next((user[k] for k in ("SERIAL", "SERIAL_NUMBER", "RECORDER_SERIAL", "SERIALNUMBER", "DEVICE_SERIAL") if user.get(k)), None)
    uid = (bx or {}).get("originator_ref") or None
    return {"make": make, "model": model, "serial": serial, "unit_id": uid, "originator": orig or None}


def read(path):
    """-> dict. ok False + error when the file is not a RIFF/RF64 wave at all; otherwise the fields below and `problems` (a list of plain sentences, empty = healthy)."""
    out = {"ok": False, "problems": []}
    try:
        size = os.path.getsize(path)
        f = open(path, "rb")
    except OSError as e:
        out["error"] = str(e)
        return out
    with f:
        h = f.read(12)
        if len(h) < 12 or h[:4] not in (b"RIFF", b"RF64", b"BW64") or h[8:12] != b"WAVE":
            out["error"] = "not a WAVE file"
            return out
        rf64 = h[:4] != b"RIFF"
        ds64 = {}
        pos = 12
        data = None
        bx = ix = None
        fmt = None
        while pos + 8 <= size:
            f.seek(pos)
            cid, csz = struct.unpack("<4sI", f.read(8))
            body = pos + 8
            if cid == b"ds64":
                b = f.read(28)
                if len(b) >= 24:
                    ds64 = {"riff": struct.unpack("<Q", b[:8])[0], "data": struct.unpack("<Q", b[8:16])[0]}
            elif cid == b"fmt ":
                b = f.read(min(csz, 40))
                if len(b) >= 16:
                    tag, ch, rate, _br, ba, bits = struct.unpack("<HHIIHH", b[:16])
                    if tag == 0xFFFE and len(b) >= 26:
                        tag = struct.unpack("<H", b[24:26])[0]
                    fmt = {"tag": tag, "channels": ch, "rate": rate, "block": ba, "bits": bits, "float": tag == 3}
            elif cid == b"data":
                dsz = csz
                if csz == 0xFFFFFFFF and ds64.get("data") is not None:
                    dsz = ds64["data"]
                data = {"offset": body, "declared": dsz}
                if csz == 0xFFFFFFFF and not ds64:
                    data["unfinalized"] = True
            elif cid == b"bext" and csz <= MAX_META:
                b = f.read(csz)
                if len(b) >= 602:
                    lo, hi = struct.unpack("<II", b[338:346])
                    bx = {"description": _txt(b[:256]), "originator": _txt(b[256:288]), "originator_ref": _txt(b[288:320]), "date": _txt(b[320:330]), "time": _txt(b[330:338]),
                          "time_reference": (hi << 32) | lo, "version": struct.unpack("<H", b[346:348])[0], "coding_history": _txt(b[602:])}
            elif cid in (b"iXML", b"ixml") and csz <= MAX_META:
                ix = parse_ixml(f.read(csz).decode("utf-8", "replace"))
            if cid == b"data" and data and data.get("declared", 0) and body + data["declared"] > size:
                break                                   # truncated: no chunk can follow
            if csz == 0xFFFFFFFF and cid == b"data":
                if ds64.get("data") is None:
                    break                               # unfinalized plain file: no way to find the next chunk
                csz = ds64["data"]                      # RF64 / BW64: the real data size is in ds64, so bext / iXML written after the audio are still found
            pos = body + csz + (csz & 1)
    if fmt is None:
        out["error"] = "no fmt chunk"
        return out
    if data is None:
        out["error"] = "no data chunk"
        return out
    if not 1 <= fmt["channels"] <= MAX_CHANNELS:
        out["error"] = "not a usable WAVE: %d channels" % fmt["channels"]                  # a header that claims thousands of channels is hostile or damaged
        return out
    if fmt["tag"] in (1, 3) and fmt["bits"] and fmt["block"] and fmt["block"] != fmt["channels"] * ((fmt["bits"] + 7) // 8):
        out["error"] = "not a usable WAVE: the block size does not match channels x bits"
        return out
    ba = fmt["block"] or max(1, fmt["channels"] * fmt["bits"] // 8)
    avail = max(0, size - data["offset"])
    declared = data["declared"]
    actual = min(declared, avail) if declared else avail
    problems = []
    if data.get("unfinalized"):
        problems.append("the recording was never finalized (data size 0xFFFFFFFF in a plain RIFF file): the recorder lost power or the card was pulled")
        actual = avail
    elif declared == 0 and avail > 0:
        problems.append("the data chunk says 0 bytes but the file holds audio: the recording was not closed properly")
        actual = avail
    elif declared > avail:
        if fmt["rate"]:
            problems.append("truncated: the header promises %.1f s but only %.1f s is in the file" % (declared / ba / fmt["rate"], avail / ba / fmt["rate"]))
        else:
            problems.append("truncated: the header promises %d bytes of sound but only %d are in the file (the sample rate in the header is 0)" % (declared, avail))
    if actual % ba:
        problems.append("the audio ends in the middle of a sample frame (%d stray bytes)" % (actual % ba))
        actual -= actual % ba
    frames = actual // ba
    out.update(ok=True, rf64=rf64, format=fmt, frames=frames, duration=frames / fmt["rate"] if fmt["rate"] else None, data_offset=data["offset"], data_bytes=actual, file_size=size,
               bext=bx, ixml=ix, problems=problems, truncated=bool(problems))
    if fmt["tag"] not in (1, 3):
        out["problems"].append("compressed WAV (format tag %d): played through ffmpeg only" % fmt["tag"])
    # start timecode: bext time_reference, else the iXML timestamp (they agree on a healthy file)
    tr = bx["time_reference"] if bx else None
    ts = (ix or {}).get("timestamp_samples")
    out["tc_samples"] = tr if tr else ts
    out["tc_source"] = "bext" if tr else ("ixml" if ts else None)
    if tr and ts and abs(tr - ts) > 1 and (ix or {}).get("timestamp_rate") in (None, fmt["rate"]):
        out["tc_mismatch"] = {"bext": tr, "ixml": ts}
    out["start_seconds"] = (out["tc_samples"] / fmt["rate"]) if out["tc_samples"] is not None and fmt["rate"] else None
    out["flags"] = flags_from(ix, (bx or {}).get("description"))
    out["recorder"] = recorder(bx, ix)
    return out
