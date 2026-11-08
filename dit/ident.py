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
    {"id": "phone", "name": "iPhone / Android phone", "markers": ["DCIM"], "naming": r"^(IMG|MVI|PXL|VID)_?\d+\.(MOV|MP4|HEIC|JPG)$",
     "records": "QuickTime/EXIF tags: Make, Model (com.apple.quicktime.model), software", "yields": "phone model", "fs": "internal storage", "hfs": None,
     "evidence": _ev(cards=UNV, fs=UNV, naming=UNV, folder=UNV, sidecar=UNV, serial=UNV)},
]
for _r in FORMAT_RULES:
    _r["verified"] = _verified(_r["evidence"])

SONY_DEVICE = re.compile(r'<Device\b([^>]*)/?>', re.I)
ATTR = re.compile(r'(\w+)="([^"]*)"')
SONY_LENS = re.compile(r'<LensUnitMetaData\b[^>]*>(.*?)</LensUnitMetaData>', re.I | re.S)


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
    for r in FORMAT_RULES:
        hit = [m for m in r["markers"] if os.path.isdir(os.path.join(mount, m))]
        nm = re.compile(r["naming"], re.I)
        named = [n for n in names if nm.search(n)]
        if (hit and r["id"] not in ("dji", "gopro", "phone", "insta360", "canon-eos")) or named:
            if r["id"] in ("dji", "gopro", "phone", "insta360", "canon-eos") and not named:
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
            txt = _read(f)
            m = SONY_DEVICE.search(txt)
            if m:
                a = dict(ATTR.findall(m.group(1)))
                ev["model"] = ev["model"] or a.get("modelName")
                ev["serial"] = ev["serial"] or a.get("serialNo")
                add("sidecar", "model", a.get("modelName"), os.path.relpath(f, mount))
                add("sidecar", "serial", a.get("serialNo"), os.path.relpath(f, mount))
            lm = SONY_LENS.search(txt)
            if lm:
                add("sidecar", "lens", " ".join(re.findall(r'value="([^"]+)"', lm.group(1))[:3]), os.path.relpath(f, mount))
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
            r = bwf.read(f).get("recorder") or {}
            if r.get("make") or r.get("model") or r.get("serial"):
                label = " ".join(x for x in (r.get("make"), r.get("model")) if x)
                add("clip-meta", "recorder", label, os.path.relpath(f, mount))
                add("clip-meta", "recorder serial", r.get("serial") or r.get("unit_id"), os.path.relpath(f, mount))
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
    return {"action": "ask", "camera": None, "level": "none",
            "reason": "no registered card and the files do not clearly name one camera" + ("" if not ms else " (weak hints: " + "; ".join(m["why"] for m in ms[:3]) + ")")}
