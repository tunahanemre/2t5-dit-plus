"""Which camera is this card from? Evidence from the CARD (folder structure, file naming, reel/clip prefix) and the
FILES (sidecar XML/SRT/RMD records, clip metadata through ffprobe/exiftool), compared with the project's cameras.

FORMAT_RULES is the per-format rule table shown in the UI and printed in the reports. `verified` is honest:
  per-claim evidence words: 'official doc' (maker manual/spec read), 'sample file' (real card/clip opened), 'unverified' (knowledge, third-party, or a hand-made synthetic sample).
  A rule with unverified claims runs only as a hint until a real card of that brand is offloaded. Nothing here ever decides to ASK less often because of it:
                a rule that finds nothing simply yields no evidence, and the chain stops and asks.
"""
from __future__ import annotations
import json, os, re, glob
from . import meta, config

OFF, SMP, UNV = "official doc", "sample file", "unverified"


def _ev(**k):
    return k


def _verified(ev):
    """One-line summary for the page and the report, built from the per-claim evidence."""
    got = {}
    for field, level in ev.items():
        got.setdefault(level, []).append(field)
    return "; ".join("%s: %s" % (lvl, ", ".join(f)) for lvl, f in sorted(got.items()))


# evidence keys: cards (slots/media), fs (file systems), naming, folder (card structure), sidecar (what records exist), serial (where model/serial live), split (spanned/split clips)
# 2026-11-01: no real camera card or clip has been seen yet, so no claim may say "sample file". Sony's parser was tested on a hand-made sample (= unverified).
FORMAT_RULES = [
    {"id": "sony", "name": "Sony XAVC / XDCAM (FX3, FX30, FX6, FX9, Venice, A7)", "markers": ["PRIVATE/M4ROOT", "M4ROOT", "PRIVATE/XDROOT", "XDROOT"],
     "naming": r"^C\d{4}\.(MP4|MXF)$", "records": "MEDIAPRO.XML (M4ROOT) + per-clip <name>M01.XML (CLIP): Device manufacturer / modelName / serialNo, LensUnitMetaData, TC, fps. XAVC S on SDHC/FAT32 splits every 4 GB (a take = several files)",
     "yields": "body model + serial, lens, TC, frame rate", "fs": "CFexpress A / SDXC exFAT; SDHC FAT32; no HFS+ (FX3 help guide)", "hfs": False,
     "evidence": _ev(cards=OFF, fs=OFF, split=OFF, folder=UNV, naming=UNV, sidecar=UNV, serial=UNV)},
    {"id": "arri", "name": "ARRI (Alexa / Amira, ProRes / MXF / ARRIRAW)", "markers": ["ARRI"], "naming": r"^[A-Z]\d{3}C\d{3}_\d{6}_R[0-9A-Z]{3,4}",
     "records": "clip name carries camera letter + reel + clip; ARRI header via exiftool (CameraModel, CameraSerialNumber, LensModel)",
     "yields": "camera letter, reel, body serial (exiftool)", "fs": "not read", "hfs": None, "evidence": _ev(cards=UNV, fs=UNV, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV)},
    {"id": "red", "name": "RED (R3D roll folders)", "markers": [], "naming": r"^[A-Z]\d{3}_C\d{3}_\w+\.(RDC|R3D)$|\.RDM$",
     "records": "<roll>.RDM / <clip>.RDC folders with .R3D + .RMD (XML-like clip metadata); exiftool reads camera model, serial, lens",
     "yields": "camera letter + reel from the name, body model + serial (exiftool)", "fs": "not read", "hfs": None, "evidence": _ev(cards=UNV, fs=UNV, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV)},
    {"id": "bmd", "name": "Blackmagic Pocket (BRAW / ProRes)", "markers": [], "naming": r"^[A-Z]\d{3}_\d{8}_C\d{3}\.braw$|^Blackmagic.*\.(braw|mov)$",
     "records": "clips sit as .braw / .mov files (no folder tree documented); BRAW carries camera model, lens, clip number and slate metadata in the file (BRAW SDK / exiftool); serial NOT confirmed",
     "yields": "camera model + lens from the file; clip name; serial only if exiftool/SDK shows it", "fs": "exFAT or HFS+, camera formats either; CFast 2.0 + SD UHS-II + USB-C SSD (BMD tech specs)", "hfs": True,
     "evidence": _ev(cards=OFF, fs=OFF, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV, split=UNV)},
    {"id": "canon", "name": "Canon Cinema EOS (XF-AVC / Cinema RAW Light: C70, C100-C500, R5 C)", "markers": ["CONTENTS/CLIPS001", "CONTENTS", "CRM"], "naming": r"^[A-Z]\d{3}[CD]\d{3}_\d{6}\w*\.(MXF|CRM|MP4)$",
     "records": "clip name <camera index letter><reel 001-999><C|D clip>_<yymmdd><2 random>_<user field>[_01P|_Proxy] (C70 manual); <clip>.XML next to MXF clips; SDHC splits stream every ~4 GB; relay recording = separate clips; double-slot = same name on both cards",
     "yields": "camera letter + reel from the name (official); body model + serial from the XML (unverified)", "fs": "SD FAT, SDHC FAT32, SDXC exFAT (C70); CFexpress/SDXC exFAT (C300 III / C500 II); no HFS+ (Canon manuals)", "hfs": False,
     "evidence": _ev(cards=OFF, fs=OFF, naming=OFF, split=OFF, folder=UNV, sidecar=UNV, serial=UNV)},
    {"id": "canon-eos", "name": "Canon EOS R5 (stills body, DCIM movies)", "markers": [], "naming": r"^[A-Z0-9]{4}\d{4}\.(MP4|CRM|JPG|CR3)$|^MVI_\d{4}\.MP4$",
     "records": "DCIM/<nnn>EOSR5/ folder, clip <4 chars><nnnn>.MP4 or .CRM (8K RAW); movies over 4 GB are not recorded to SD (CFexpress / SDXC record one file); body model/serial from exiftool",
     "yields": "model/serial from exiftool only", "fs": "CFexpress and SDXC exFAT, SD/SDHC FAT32 (Canon KB); no HFS+", "hfs": False,
     "evidence": _ev(cards=OFF, fs=OFF, split=OFF, folder=UNV, naming=UNV, sidecar=UNV, serial=UNV)},
    {"id": "dji", "name": "DJI (Ronin 4D, Osmo Action / Pocket / 360, Mavic)", "markers": ["DCIM"], "naming": r"^DJI_\d{4}(_\d{3})?\.(MP4|MOV)$|^DJI_\d{14}_\d{4}_D\.(MP4|MOV)$",
     "records": "DJI_xxxx.SRT subtitle sidecar (ISO, shutter, fnum, focal length per frame), .LRF proxy, MP4/MOV tags via ffprobe/exiftool", "yields": "model from the file tags, lens settings from SRT",
     "fs": "microSD exFAT (FAT32 under 64 GB); no HFS+", "hfs": False, "evidence": _ev(cards=UNV, fs=UNV, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV, split=UNV)},
    {"id": "gopro", "name": "GoPro (HERO6 Black to HERO13 Black, MAX, MAX2, HERO, LIT HERO)", "markers": ["DCIM"], "naming": r"^G[HXOP]\d{6}\.(MP4|LRV|THM|360)$|^GOPR\d{4}\.|^G[LS]\d{6}\.(LRV|360)$",
     "records": "DCIM/100GOPRO/ GH|GX + chapter(2) + clip(4).MP4 with GL...LRV and .THM of the same number; chapters GH01xxxx, GH02xxxx are ONE take and must stay together; MISC/version.txt (camera type, firmware); GPMF telemetry in the MP4",
     "yields": "camera type from version.txt; take = same last 4 digits across chapters", "fs": "microSD exFAT (large) / FAT32 (small, 4 GB chapters); no HFS+ (third-party)", "hfs": False,
     "evidence": _ev(cards=UNV, fs=UNV, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV, split=UNV)},
    {"id": "insta360", "name": "Insta360 (X3-X6, Ace / Ace Pro, GO series)", "markers": ["DCIM"], "naming": r"^(VID|LRV|IMG|PRO_VID|PRO_LRV)_\d{8}_\d{6}_\d{2}_\d{3}\.(insv|insp|mp4|lrv)$",
     "records": "DCIM/Camera01/ VID_<date>_<time>_00_<n>.insv (360 master) with LRV_<same>_01_<n>.insv/.lrv proxy; X3 writes two lens files (_00_ and _10_) per take, X4 and later one; every .insv/.lrv of one stamp stays together",
     "yields": "pair/take grouping from the name; model from exiftool", "fs": "microSD exFAT; no HFS+ (unverified)", "hfs": False,
     "evidence": _ev(naming=OFF, split=OFF, cards=UNV, fs=UNV, folder=UNV, sidecar=UNV, serial=UNV)},
    {"id": "recorder", "name": "Sound recorder (Sound Devices, Zoom, Tascam, Zaxcom, Nagra ...)", "markers": [], "naming": r"^(ZOOM\d{4}.*|TASCAM_\d{4}.*|\d{6}_\d{3,4}.*|[A-Za-z0-9_-]+)\.(WAV|BWF)$",
     "records": "Broadcast WAV: the bext originator names the recorder (make + model), originator_reference is its unit id; iXML carries scene / take / tape / track names and may carry a serial",
     "yields": "recorder make + model (+ serial when iXML has one), start timecode, track names", "fs": "SD / CF exFAT or FAT32 (not read)", "hfs": None,
     "evidence": _ev(naming=UNV, serial=UNV, cards=UNV, fs=UNV, folder=UNV, sidecar=UNV)},
    {"id": "dcim-camera", "name": "Hybrid / mirrorless bodies (Panasonic LUMIX, Nikon Z, Fujifilm X / GFX: DCIM movies)", "markers": [],
     "naming": r"^(P\d{7}|_?DSC_?\d{4}|DSCF\d{4}|_DSC\d{4})\.(MOV|MP4|MXF)$",
     "records": "DCIM/<nnn>_PANA / <nnn>NIKON / <nnn>_FUJI folders, one MOV or MP4 per clip; body model and serial from the clip's EXIF/QuickTime tags (exiftool)",
     "yields": "model/serial from exiftool only", "fs": "SDXC / CFexpress / XQD exFAT, SDHC FAT32 (not read per model)", "hfs": None,
     "evidence": _ev(cards=UNV, fs=UNV, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV, split=UNV)},
    {"id": "phone", "name": "iPhone / Android phone", "markers": ["DCIM"], "naming": r"^(IMG|MVI|PXL|VID)_?\d+\.(MOV|MP4|HEIC|JPG)$",
     "records": "QuickTime/EXIF tags: Make, Model (com.apple.quicktime.model), software", "yields": "phone model", "fs": "internal storage", "hfs": None,
     "evidence": _ev(cards=UNV, fs=UNV, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV)},
]
for _r in FORMAT_RULES:
    _r["verified"] = _verified(_r["evidence"])

ATTR = re.compile(r'(\w+)="([^"]*)"')
SIDECAR_MAX = 65536                      # a Sony sidecar is a few KB: only the first 64 KB of a file is ever read for identification
_TAG_MAX = 2000                          # an opening tag longer than this is not one


def _tag_at(low, name, start=0):
    """The first well-formed `<name ...>` of `low` (lower-cased bytes): -> (index after '>', attribute bytes) or None.
    Plain find() calls, no regex: the cost is linear in the file however hostile it is (a file of '<Device ' repeated used to take seconds)."""
    key = b"<" + name
    i = low.find(key, start)
    while i != -1:
        j = i + len(key)
        nxt = low[j:j + 1]
        if nxt and not (nxt.isalnum() or nxt == b"_"):
            e = low.find(b">", j, j + _TAG_MAX)
            if e != -1:
                return e + 1, j, e
        i = low.find(key, i + 1)
    return None


def sony_device(raw):
    """-> the attribute text of the first <Device ...> tag in the sidecar bytes, else None."""
    raw = raw[:SIDECAR_MAX]
    t = _tag_at(raw.lower(), b"device")
    if not t:
        return None
    _after, a, b = t
    return raw[a:b].decode("utf-8", "ignore").rstrip("/")


def sony_lens(raw):
    """-> the text between <LensUnitMetaData ...> and </LensUnitMetaData> (first block, at most 20 KB), else None."""
    raw = raw[:SIDECAR_MAX]
    low = raw.lower()
    t = _tag_at(low, b"lensunitmetadata")
    if not t:
        return None
    after = t[0]
    end = low.find(b"</lensunitmetadata>", after)
    if end == -1:
        return None
    return raw[after:min(end, after + 20000)].decode("utf-8", "ignore")


def _read_bytes(p, n=SIDECAR_MAX):
    try:
        with open(p, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def _read(p, n=200000):
    try:
        with open(p, "rb") as f:
            return f.read(n).decode("utf-8", "ignore")
    except OSError:
        return ""


def _walk(mount, limit=4000):
    k = 0
    for root, dirs, files in os.walk(mount):
        dirs[:] = sorted(d for d in dirs if d not in config.SKIP_NAMES and not d.startswith("._"))
        for f in sorted(files):
            if f.startswith("._") or f in config.SKIP_NAMES:
                continue
            yield os.path.join(root, f)
            k += 1
            if k >= limit:
                return


def read_evidence(mount, max_clips=3):
    """-> {'formats':[ids], 'items':[{'kind','field','value','source'}], 'model','serial','letters':[...], 'reels':[...], 'sidecars':[rel...]}"""
    ev = {"formats": [], "items": [], "model": None, "serial": None, "letters": [], "reels": [], "sidecars": []}
    def add(kind, field, value, source):
        if value not in (None, ""):
            ev["items"].append({"kind": kind, "field": field, "value": str(value), "source": source})
    files = list(_walk(mount))
    names = [os.path.basename(f) for f in files]
    from . import gopro
    gp = any((gopro.parse(n) or {}).get("kind") in ("video", "proxy", "thumb", "audio", "photo", "series", "raw") for n in names)      # GoPro's own names are specific; the generic DCIM / any-.WAV rules must not outvote them
    for r in FORMAT_RULES:
        hit = [m for m in r["markers"] if os.path.isdir(os.path.join(mount, m))]
        nm = re.compile(r["naming"], re.I)
        named = [n for n in names if nm.search(n)]
        if gp and r["id"] in ("canon-eos", "dcim-camera", "phone", "dji", "insta360"):
            continue
        if gp and r["id"] == "recorder":
            named = [n for n in named if not gopro.is_camera_audio(n)]          # the RAW-audio .WAV of a GoPro take is the camera's own sound, not a sound recorder
        if (hit and r["id"] not in ("dji", "gopro", "phone", "insta360", "canon-eos", "dcim-camera")) or named:
            if r["id"] in ("dji", "gopro", "phone", "insta360", "canon-eos", "dcim-camera") and not named:
                continue
            ev["formats"].append(r["id"])
            add("folder/naming", "format", r["name"], (hit[0] if hit else named[0]))
    for n in names:
        m = re.match(r"^([A-Z])(\d{3})[CD]?\d{0,3}_", n) or re.match(r"^([A-Z])(\d{3})_C\d{3}", n)
        if m and m.group(1) not in ev["letters"]:
            ev["letters"].append(m.group(1)); ev["reels"].append(m.group(1) + m.group(2))
    if ev["letters"]:
        add("naming", "camera letter / reel", "%s / %s" % (",".join(ev["letters"]), ",".join(ev["reels"][:4])), "file names")
    # --- Sony records
    for f in files:
        b = os.path.basename(f).upper()
        if b.endswith("M01.XML") or b == "MEDIAPRO.XML":
            ev["sidecars"].append(os.path.relpath(f, mount))
            txt = _read_bytes(f)
            dev = sony_device(txt)
            if dev is not None:
                a = dict(ATTR.findall(dev))
                ev["model"] = ev["model"] or a.get("modelName")
                ev["serial"] = ev["serial"] or a.get("serialNo")
                add("sidecar", "model", a.get("modelName"), os.path.relpath(f, mount))
                add("sidecar", "serial", a.get("serialNo"), os.path.relpath(f, mount))
            lm = sony_lens(txt)
            if lm is not None:
                add("sidecar", "lens", " ".join(re.findall(r'value="([^"]+)"', lm)[:3]), os.path.relpath(f, mount))
    for f in files:
        b = os.path.basename(f)
        up = b.upper()
        if up == "VERSION.TXT" and "/MISC/" in f.upper():
            ev["sidecars"].append(os.path.relpath(f, mount))
            t = _read(f, 4000)
            mm = re.search(r'"camera type"\s*:\s*"([^"]+)"', t)
            ev["model"] = ev["model"] or (mm.group(1) if mm else None)
            add("sidecar", "model", mm.group(1) if mm else None, os.path.relpath(f, mount))
        elif up.endswith((".SRT", ".RMD", ".XML", ".MIF", ".ALE", ".BIM", ".SIDECAR", ".LRV", ".THM")) and os.path.relpath(f, mount) not in ev["sidecars"]:
            ev["sidecars"].append(os.path.relpath(f, mount))
    # --- clip metadata through the tools (first few clips)
    seen = 0
    for f in files:
        if meta.is_media(f) and os.path.splitext(f)[1].lower() not in (".jpg", ".jpeg", ".png", ".wav", ".mp3"):
            m = meta.probe(f)
            for key in ("camera", "body_serial", "lens"):
                add("clip-meta", key, m.get(key), os.path.relpath(f, mount))
            ev["serial"] = ev["serial"] or m.get("body_serial")
            if m.get("camera") and not ev["model"] and not str(m["camera"]).lower().startswith("lavf"):
                ev["model"] = m["camera"]
            seen += 1
            if seen >= max_clips:
                break
    # --- a sound recorder's card: the BWF header names the recorder (originator) and may carry a serial (iXML); this is how a sound card maps to a sound operator like a camera card
    from . import bwf
    seen = 0
    for f in files:
        if os.path.splitext(f)[1].lower() in (".wav", ".bwf") and not os.path.basename(f).startswith("._"):
            try:
                r = bwf.read(f).get("recorder") or {}
            except Exception:                                  # one hostile or damaged file must not stop the card from being identified
                r = {}
            if r.get("make") or r.get("model") or r.get("serial"):
                label = " ".join(x for x in (r.get("make"), r.get("model")) if x)
                add("clip-meta", "recorder", label, os.path.relpath(f, mount))
                add("clip-meta", "recorder serial", r.get("serial"), os.path.relpath(f, mount))
                ev["model"] = ev["model"] or label
                ev["serial"] = ev["serial"] or r.get("serial")
                if "recorder" not in ev["formats"]:
                    ev["formats"].append("recorder")
            seen += 1
            if seen >= 3:
                break
    ev["items"] = ev["items"][:40]
    return ev


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def letter_of(label):
    s = (label or "").strip()
    m = re.match(r"^([A-Za-z])[\s_-]+cam(?:era)?$", s, re.I)                    # 'A CAM', 'A-Cam', 'B Cam'
    if m:
        return m.group(1).upper()
    m = re.match(r"^cam(?:era)?[\s_-]*([A-Za-z])$", s, re.I)                    # 'Cam A', 'Camera B', 'CAM-C', 'CamA'
    if m:
        return m.group(1).upper()
    m = re.search(r"(?:^|[\s_-])([A-Z])$", s)                                   # a lone capital at the end: 'Alexa Mini B', 'A'
    if m:
        return m.group(1)
    m = re.search(r"[a-z]([A-Z])$", s)                                          # 'AlexaB'
    return m.group(1) if m else None


def match_cameras(ev, cameras):
    """-> list of {'camera':row,'strength':'serial|model|letter','why':str}, strongest first."""
    out = []
    for c in cameras:
        why = []
        strength = None
        if ev.get("serial") and c.get("body_serial") and norm(ev["serial"]) == norm(c["body_serial"]):
            strength = "serial"; why.append("body serial %s matches %s" % (ev["serial"], c["label"]))
        elif ev.get("model") and c.get("model") and norm(c["model"]) and (norm(c["model"]) in norm(ev["model"]) or norm(ev["model"]) in norm(c["model"])):
            strength = "model"; why.append("camera model %s matches %s (%s)" % (ev["model"], c["label"], c["model"]))
        elif letter_of(c.get("label")) and letter_of(c["label"]) in (ev.get("letters") or []):
            strength = "letter"; why.append("file names start with %s, the letter of %s" % (letter_of(c["label"]), c["label"]))
        if strength:
            out.append({"camera": c, "strength": strength, "why": "; ".join(why)})
    order = {"serial": 0, "model": 1, "letter": 2}
    out.sort(key=lambda m: order[m["strength"]])
    return out


def decide(ev, cameras, card_camera_id=None):
    """The combination rule. Returns {'action': 'start'|'ask', 'camera': row|None, 'reason': str, 'level': 'agree|files-only|conflict|none|card-only'}"""
    ms = match_cameras(ev, cameras)
    strong = [m for m in ms if m["strength"] in ("serial",)] or []
    clear = None
    if strong and len({m["camera"]["id"] for m in strong}) == 1:
        clear = strong[0]
    else:
        models = [m for m in ms if m["strength"] == "model"]
        if len({m["camera"]["id"] for m in models}) == 1 and not strong:
            same_model = [c for c in cameras if c.get("model") and norm(c["model"]) == norm(models[0]["camera"]["model"])]
            if len(same_model) == 1:
                clear = models[0]
    if card_camera_id:
        card_cam = next((c for c in cameras if c["id"] == card_camera_id), None)
        if clear and clear["camera"]["id"] != card_camera_id:
            return {"action": "ask", "camera": card_cam, "level": "conflict",
                    "reason": "the card is registered to %s but its files say %s (%s)" % (card_cam["label"] if card_cam else "?", clear["camera"]["label"], clear["why"])}
        return {"action": "start", "camera": card_cam, "level": "agree" if clear else "card-only",
                "reason": ("card and files agree: " + clear["why"]) if clear else "registered card; the files name no camera to contradict it"}
    if clear:
        return {"action": "start", "camera": clear["camera"], "level": "files-only", "reason": "unknown card, but the files identify %s: %s" % (clear["camera"]["label"], clear["why"])}
    det = detect(ev.get("items") or [])
    if det:                                                       # the card's own files name the camera: say so; what is missing is a project camera to file it under
        return {"action": "ask", "camera": None, "level": "detected", "detected": det,
                "reason": "%s was detected from the card's own files (%s), but this project has no camera for it yet." % (det["label"], "; ".join(det["basis"][:2]))}
    return {"action": "ask", "camera": None, "level": "none",
            "reason": "no registered card and the files do not clearly name one camera" + ("" if not ms else " (weak hints: " + "; ".join(m["why"] for m in ms[:3]) + ")")}


def detect(items):
    """The camera the card's OWN files name, from stored evidence rows: {label, maker, model, basis[], overruled[]} or None.
    A model in a sidecar (MISC/version.txt, Sony MEDIAPRO.XML ...) and the clip metadata outweigh folder and file-name guesses: a generic DCIM / naming match for
    another maker (Canon EOS, a sound recorder) is listed as overruled, never as the answer."""
    from . import gopro
    g = gopro.identity(items)
    if g:
        return g
    for e in items or []:
        if e.get("kind") == "sidecar" and e.get("field") == "model" and e.get("value"):
            over = [x for x in items if x.get("kind") == "folder/naming" and x.get("value")]
            return {"maker": None, "model": e["value"], "label": e["value"], "basis": ["camera model “%s” in %s" % (e["value"], e.get("source"))],
                    "overruled": ["%s (from %s)" % (x["value"], x.get("source")) for x in over]}
    return None


# ---------------------------------------------------------------------------------------------------------------------------------------
# CLIPNAMES: how each camera family names its clips and how the number runs. Read by dit/gaps.py (the missing-clip and missing-reel check).
# Evidence words are the same three as FORMAT_RULES. Nothing here is "sample file": no real card of these cameras has been opened yet
# (card safety spec 2026-11-08, section C.1). An unverified counter rule still reports a gap, with the words "(counter rule for X is unverified)".
# groups: cam (camera letter), reel, clip, series (Canon C/D), chapter, seg.  counter: per_reel | continuous | per_card | unknown.
# ---------------------------------------------------------------------------------------------------------------------------------------
_N = r"(?P<%s>%s)"
CLIPNAMES = [
    {"id": "arri", "name": "ARRI Alexa Mini / LF / 35, Amira", "rules": [r"^(?P<cam>[A-Z])(?P<reel>\d{3})C(?P<clip>\d{3})_(?P<date>\d{6})_(?P<id>[0-9A-Z]{3,5})(?:_(?P<frame>\d{6}))?$"],
     "unit": "file (ARRIRAW frame files in one clip folder are one clip)", "counter": "per_reel", "reel_counted": True, "shares_stills": False,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge; no ARRI manual or sample file read yet", "gap_default": True},
    {"id": "red", "name": "RED DSMC2 / DSMC3 / Komodo", "rules": [r"^(?P<cam>[A-Z])(?P<reel>\d{3})_C(?P<clip>\d{3})_(?P<stamp>\d{4})(?P<id>[A-Z0-9]{2})(?:_(?P<seg>\d{3}))?$"],
     "unit": "the .RDC clip (segments _001 _002 are one clip)", "counter": "per_reel", "reel_counted": True, "shares_stills": False,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge; the same format is in camprofile.PROFILES (red)", "gap_default": True},
    {"id": "bmd", "name": "Blackmagic Pocket / URSA (BRAW)", "rules": [r"^(?P<cam>[A-Z])(?P<reel>\d{3})_(?P<stamp>\d{8})_C(?P<clip>\d{3})$"],
     "unit": "file", "counter": "per_reel", "reel_counted": True, "shares_stills": False,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge (the existing rule's own text says naming=unverified)", "gap_default": True},
    {"id": "sony", "name": "Sony XAVC / XDCAM (FX3, FX30, FX6, FX9, A7)", "rules": [r"^C(?P<clip>\d{4})(?:S\d{2})?$"],
     "unit": "file (a 4 GB FAT32 split continues in the next number)", "counter": "continuous", "reel_counted": False, "shares_stills": False,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "split: official doc (FX3 help guide, cameras._SONY_A); naming and counter: unverified. The File Number menu (Series / Reset) is always decided by the data", "gap_default": True},
    {"id": "venice", "name": "Sony Venice / Venice 2", "rules": [r"^(?P<cam>[A-Z])(?P<reel>\d{3})C(?P<clip>\d{3})_(?P<date>\d{6})_(?P<id>[0-9A-Z]{3,5})$"],
     "unit": "file", "counter": "per_reel", "reel_counted": True, "shares_stills": False, "auto": False,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "same shape as ARRI; used only when the camera is a Sony", "gap_default": True},
    {"id": "canon_cinema", "name": "Canon C70, C300 III, C500 II, R5 C", "rules": [r"^(?P<cam>[A-Z])(?P<reel>\d{3})(?P<series>[CD])(?P<clip>\d{3})_(?P<date>\d{6})(?P<id>[A-Z0-9]{2})(?:_(?P<user>[A-Za-z0-9]+?))?(?:_(?:01P|Proxy))?$"],
     "unit": "clip (the _01P / _Proxy file is the same clip; a double-slot copy has the same name)", "counter": "per_reel", "reel_counted": True, "shares_stills": False,
     "evidence": {"naming": OFF, "counter": UNV}, "src": "naming: EOS C70 manual (already cited at the canon row of FORMAT_RULES); counter per reel: unverified. Clip numbers run C001..C999 then D001..D999", "gap_default": True},
    {"id": "canon_eos", "name": "Canon EOS (R5 etc.) MP4", "rules": [r"^(?:MVI|IMG)_(?P<clip>\d{4})$"],
     "unit": "file", "counter": "unknown", "reel_counted": False, "shares_stills": True, "brands": ["canon"],
     "evidence": {"naming": UNV, "counter": UNV}, "src": "menu File numbering (continuous / auto reset / manual reset): decided by the data", "gap_default": True},
    {"id": "dji", "name": "DJI (Ronin 4D, Osmo, Mavic)", "rules": [r"^DJI_(?P<clip>\d{4})$", r"^DJI_(?P<stamp>\d{14})_(?P<clip>\d{4})_(?P<mode>[A-Z])$"],
     "unit": "file (4 GB splits continue in the next number)", "counter": "continuous", "reel_counted": False, "shares_stills": True, "brands": ["dji"],
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge; photos DJI_0001.JPG use the same counter", "gap_default": True},
    {"id": "gopro", "name": "GoPro HERO6 Black to newest, MAX", "rules": [r"^G[HXLP](?P<chapter>\d{2})(?P<clip>\d{4})$", r"^GOPR(?P<clip>\d{4})$", r"^GP(?P<chapter>\d{2})(?P<clip>\d{4})$"],
     "unit": "the clip number (chapters 01, 02 ... are one clip)", "counter": "continuous", "reel_counted": False, "shares_stills": True, "brands": ["gopro"],
     "evidence": {"naming": UNV, "counter": UNV}, "src": "third-party sources (as cameras._GOPRO says)", "gap_default": True},
    {"id": "insta360", "name": "Insta360 X3 to X6, Ace, GO", "rules": [r"^(?:VID|LRV|PRO_VID|PRO_LRV|IMG)_(?P<date>\d{8})_(?P<time>\d{6})_(?P<lens>\d{2})_(?P<clip>\d{3})$"],
     "unit": "recording (both lens files and the LRV proxy are one)", "counter": "unknown", "reel_counted": False, "shares_stills": False, "brands": ["insta"],
     "evidence": {"naming": OFF, "counter": UNV}, "src": "naming: onlinemanual pages (ident insta360 row); counter unknown", "gap_default": False,
     "why_off": "the counter rule for Insta360 is not known, so no gap is reported"},
    {"id": "lumix", "name": "Panasonic LUMIX", "rules": [r"^P(?P<folder>\d{3})(?P<clip>\d{4})$"],
     "unit": "file (FAT32 splits continue in the next number)", "counter": "continuous", "reel_counted": False, "shares_stills": True, "brands": ["panasonic", "lumix"],
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge", "gap_default": True},
    {"id": "iphone", "name": "iPhone / Android phones", "rules": [r"^IMG_(?P<clip>\d{4})$"],
     "unit": "file", "counter": "continuous", "reel_counted": False, "shares_stills": True, "brands": ["apple", "iphone", "samsung", "google", "pixel"],
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge", "gap_default": False,
     "why_off": "phone counters are shared with photos and takes are deleted; no gap is reported"},
    {"id": "zoom", "name": "Zoom recorders", "rules": [r"^ZOOM(?P<clip>\d{4})(?:_(?:Tr\d+|LR|MS))?$"],
     "unit": "take (the track files of one take are one)", "counter": "continuous", "reel_counted": False, "shares_stills": False, "sound": True,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge", "gap_default": False,
     "why_off": "sound mixers delete false starts and bad takes in the recorder, restart counters per day or card and record one take to two cards, so a missing take is usually deleted on the recorder"},
    {"id": "tascam", "name": "Tascam recorders", "rules": [r"^TASCAM_(?P<clip>\d{4})(?:S\d+)?$"],
     "unit": "take", "counter": "continuous", "reel_counted": False, "shares_stills": False, "sound": True,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge", "gap_default": False,
     "why_off": "sound mixers delete false starts and bad takes in the recorder, so a missing take is usually deleted on the recorder"},
    {"id": "rec_date_take", "name": "Other recorders (date and take)", "rules": [r"^(?P<date>\d{6})_(?P<clip>\d{3,4})$", r"^(?P<scene>\w+)_(?P<take>\w+)$"],
     "unit": "take", "counter": "unknown", "reel_counted": False, "shares_stills": False, "sound": True,
     "evidence": {"naming": UNV, "counter": UNV}, "src": "knowledge (ident.py recorder rule)", "gap_default": False,
     "why_off": "recorder take numbers have no running counter, so no gap is reported"},
]
CLIPNAMES_BY_ID = {r["id"]: r for r in CLIPNAMES}
