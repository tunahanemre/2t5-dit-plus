"""Which camera is this card from? Evidence from the CARD (folder structure, file naming, reel/clip prefix) and the
FILES (sidecar XML/SRT/RMD records, clip metadata through ffprobe/exiftool), compared with the project's cameras.

FORMAT_RULES is the per-format rule table shown in the UI and printed in the reports. `verified` is honest:
  'synthetic' = parser written to the vendor's published structure and tested only on a hand-made sample of it;
  'no'        = rule written from documentation/knowledge, never run on a real card from this camera. It runs only as a
                hint until a real card of that brand is offloaded. Nothing here ever decides to ASK less often because of it:
                a rule that finds nothing simply yields no evidence, and the chain stops and asks.
"""
from __future__ import annotations
import json, os, re, glob
from . import meta, config

FORMAT_RULES = [
    {"id": "sony", "name": "Sony XAVC / XDCAM (FX, Venice, A7)", "markers": ["PRIVATE/M4ROOT", "M4ROOT", "PRIVATE/XDROOT", "XDROOT"],
     "naming": r"^C\d{4}\.(MP4|MXF)$", "records": "MEDIAPRO.XML (M4ROOT) + per-clip <name>M01.XML (CLIP): Device manufacturer / modelName / serialNo, LensUnitMetaData, TC, fps",
     "yields": "body model + serial, lens, TC, frame rate", "verified": "synthetic"},
    {"id": "arri", "name": "ARRI (Alexa / Amira, ProRes / MXF / ARRIRAW)", "markers": ["ARRI"], "naming": r"^[A-Z]\d{3}C\d{3}_\d{6}_R[0-9A-Z]{3,4}",
     "records": "clip name carries camera letter + reel + clip; ARRI header via exiftool (CameraModel, CameraSerialNumber, LensModel)",
     "yields": "camera letter, reel, body serial (exiftool)", "verified": "no"},
    {"id": "red", "name": "RED (R3D roll folders)", "markers": [], "naming": r"^[A-Z]\d{3}_C\d{3}_\w+\.(RDC|R3D)$|\.RDM$",
     "records": "<roll>.RDM / <clip>.RDC folders with .R3D + .RMD (XML-like clip metadata); exiftool reads camera model, serial, lens",
     "yields": "camera letter + reel from the name, body model + serial (exiftool)", "verified": "no"},
    {"id": "bmd", "name": "Blackmagic (BRAW / ProRes)", "markers": [], "naming": r"^[A-Z]\d{3}_\d{8}_C\d{3}\.braw$|^Blackmagic",
     "records": "BRAW embeds camera model, serial, lens in the file header (BRAW SDK / exiftool); clip name = reel(camera letter+number)_date_clip",
     "yields": "camera letter + reel from the name; serial only with the BRAW SDK / exiftool", "verified": "no"},
    {"id": "canon", "name": "Canon Cinema (XF-AVC / Cinema RAW Light)", "markers": ["CONTENTS/CLIPS001", "CONTENTS"], "naming": r"^[A-Z]\d{3}C\d{3}_\d{6}\w*\.(MXF|CRM)$",
     "records": "<clip>.XML next to each clip (Device ModelName / SerialNo), INDEX.MIF in CONTENTS", "yields": "body model + serial", "verified": "no"},
    {"id": "dji", "name": "DJI (Ronin 4D, Mavic, Osmo)", "markers": ["DCIM"], "naming": r"^DJI_\d{4}(_\d{3})?\.(MP4|MOV)$",
     "records": "DJI_xxxx.SRT subtitle sidecar (ISO, shutter, fnum, focal length per frame), MP4/MOV tags via ffprobe/exiftool", "yields": "model from the file tags, lens settings from SRT", "verified": "no"},
    {"id": "gopro", "name": "GoPro", "markers": ["DCIM"], "naming": r"^G[HXOP]\d{6}\.(MP4|LRV|THM)$|^GOPR\d{4}\.",
     "records": "MISC/version.txt (camera type, firmware) and GPMF in the MP4", "yields": "camera type from version.txt", "verified": "no"},
    {"id": "phone", "name": "iPhone / Android phone", "markers": ["DCIM"], "naming": r"^(IMG|MVI|PXL|VID)_?\d+\.(MOV|MP4|HEIC|JPG)$",
     "records": "QuickTime/EXIF tags: Make, Model (com.apple.quicktime.model), software", "yields": "phone model", "verified": "no"},
]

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
        if (hit and r["id"] not in ("dji", "gopro", "phone")) or named:
            if r["id"] in ("dji", "gopro", "phone") and not named:
                continue
            ev["formats"].append(r["id"])
            add("folder/naming", "format", r["name"], (hit[0] if hit else named[0]))
    for n in names:
        m = re.match(r"^([A-Z])(\d{3})C?\d{0,3}_", n) or re.match(r"^([A-Z])(\d{3})_C\d{3}", n)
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
    ev["items"] = ev["items"][:40]
    return ev


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def letter_of(label):
    m = re.search(r"([A-Z])\s*$", (label or "").strip())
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
