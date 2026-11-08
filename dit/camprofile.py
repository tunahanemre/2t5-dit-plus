"""Camera behaviour profiles: what a card IS and how that camera behaves, found by itself from the card and the files, no user choice.

Detection order (each source adds to a score; the best profile wins, a tie goes to the first row):
  1. the card's folder structure and marker files (GoPro DCIM/100GOPRO + MISC/version.txt, Sony PRIVATE/M4ROOT, Canon CONTENTS/CLIPS001, Panasonic PRIVATE/PANA_GRP, RED *.RDC, DJI DCIM/100MEDIA ...)
  2. the file metadata (QuickTime make / model / firmware tags, GoPro version.txt camera type + firmware, exiftool model)
  3. the naming convention
The PROFILES table is DATA: adding a camera is adding a row. Each row names the behaviour rules that apply (the code for each rule is in takes.py / avsync.py; a rule is deterministic and
documented, not a guess): chapters / spanned-file joins, sidecars (kept, attached to the clip, never listed as clips), a camera WAV recorded next to the video, the naming fields, the
thumbnail source. A card nothing matches gets the generic profile, is flagged "unknown pattern" and its evidence is saved (event `camera_unknown`) so a row can be added later.
`evidence` on a rule says where it comes from: 'vendor doc' (the maker documents it), 'file metadata' (read from real files), 'unverified' (known behaviour, no sample file seen here)."""
from __future__ import annotations
import json, os, re
from . import db

# join rules (implemented in takes.py)
GOPRO_CH, GOPRO_OLD, DJI_SPLIT, FAT32_SPLIT, RED_SEG, INSTA_LENS = "gopro-chapters", "gopro-gopr-gp", "dji-split", "fat32-split", "red-segments", "insta-lens"

PROFILES = [
    {"id": "gopro", "name": "GoPro", "folders": ["DCIM/100GOPRO", "DCIM/101GOPRO", "MISC"], "files": [r"(^|/)MISC/version\.txt$", r"(^|/)DCIM/\d{3}GOPRO/"], "tags": [r"gopro"], "naming": r"^G[HXLP]\d{6}\.(MP4|LRV|THM|WAV)$|^GOPR\d{4}\.|^GP\d{6}\.",
     "joins": [GOPRO_CH, GOPRO_OLD], "sidecars": {".lrv": "low-res proxy", ".thm": "thumbnail", ".wav": "camera WAV (GoPro RAW audio)"}, "camera_wav": True, "thumb": "video", "preview": "lrv",
     "fields": r"^G(?P<codec>[HX])(?P<chapter>\d{2})(?P<clip>\d{4})\.", "model_from": "version.txt", "evidence": {"chapters": "vendor doc", "sidecars": "vendor doc", "camera_wav": "vendor doc", "detect": "file metadata"},
     "note": "HERO6 Black and later: GH = AVC, GX = HEVC, chapter 01, 02 ... then the file number; GOPR0123 then GP010123 on older cameras. RAW Audio writes <same name>.WAV next to the MP4."},
    {"id": "insta360", "name": "Insta360", "folders": ["DCIM/Camera01"], "files": [], "tags": [r"insta360"], "naming": r"^(VID|LRV|PRO_VID|PRO_LRV|IMG)_\d{8}_\d{6}_\d{2}_\d{3}\.(insv|insp|mp4|lrv)$",
     "joins": [INSTA_LENS], "sidecars": {".lrv": "low-res proxy"}, "camera_wav": False, "thumb": "video", "preview": "lrv", "fields": r"^(?P<kind>[A-Z_]+)_(?P<date>\d{8})_(?P<time>\d{6})_(?P<lens>\d{2})_(?P<clip>\d{3})\.",
     "model_from": "tags", "evidence": {"lens pair": "vendor doc", "detect": "unverified"}, "note": "Two-lens models write _00_ and _10_ files for one recording, plus an LRV proxy with the same stamp and number."},
    {"id": "dji", "name": "DJI", "folders": ["DCIM/100MEDIA", "DCIM/101MEDIA", "DCIM/100DJI"], "files": [], "tags": [r"\bdji\b"], "naming": r"^DJI_\d{4}(_\d{3})?\.(MP4|MOV|SRT|LRF)$|^DJI_\d{14}_\d{4}_D\.(MP4|MOV|SRT|LRF)$",
     "joins": [DJI_SPLIT], "sidecars": {".srt": "flight / telemetry subtitles", ".lrf": "low-res proxy"}, "camera_wav": False, "thumb": "video", "preview": "lrf", "fields": r"^DJI_(?P<clip>\d{4})",
     "model_from": "tags", "evidence": {"split": "vendor doc", "detect": "unverified"}, "note": "Recording continues in the next numbered file at the 4 GB file limit."},
    {"id": "sony", "name": "Sony XAVC / XDCAM", "folders": ["PRIVATE/M4ROOT", "M4ROOT", "PRIVATE/XDROOT", "XDROOT"], "files": [r"MEDIAPRO\.XML$"], "tags": [r"sony"], "naming": r"^C\d{4}(M\d{2})?\.(MP4|MXF|XML)$",
     "joins": [FAT32_SPLIT], "sidecars": {".xml": "clip metadata (model, serial, lens)"}, "camera_wav": False, "thumb": "video", "preview": "video", "fields": r"^C(?P<clip>\d{4})",
     "model_from": "sidecar", "evidence": {"split": "vendor doc", "detect": "unverified"}, "note": "FAT32 cards split at 4 GB; the next clip number continues the recording (timecode proves it)."},
    {"id": "canon", "name": "Canon Cinema EOS / XF", "folders": ["CONTENTS/CLIPS001", "CONTENTS"], "files": [], "tags": [r"canon"], "naming": r"^[A-Z]\d{3}C\d{3}_\w+\.(MXF|CRM|MP4|XML)$|^MVI_\d{4}\.MP4$",
     "joins": [FAT32_SPLIT], "sidecars": {".xml": "clip metadata"}, "camera_wav": False, "thumb": "video", "preview": "video", "fields": r"^(?P<camera>[A-Z])(?P<reel>\d{3})(?P<kind>[CD])(?P<clip>\d{3})_",
     "model_from": "tags", "evidence": {"split": "vendor doc", "relay": "vendor doc"}, "note": "FAT32 splits join; relay recording continues on the OTHER card, so it is another offload and stays a separate clip."},
    {"id": "panasonic", "name": "Panasonic LUMIX / P2", "folders": ["PRIVATE/PANA_GRP", "PRIVATE/AVCHD", "CONTENTS/CLIP"], "files": [], "tags": [r"panasonic|lumix"], "naming": r"^P\d{7}\.(MOV|MP4)$|^\d{4}[A-Z]{2}\.MXF$",
     "joins": [FAT32_SPLIT], "sidecars": {}, "camera_wav": False, "thumb": "video", "preview": "video", "fields": r"^P(?P<folder>\d{3})(?P<clip>\d{4})\.", "model_from": "tags",
     "evidence": {"split": "vendor doc", "detect": "unverified"}, "note": "FAT32 / SDHC recordings split at 4 GB into consecutive numbers."},
    {"id": "red", "name": "RED", "folders": [], "files": [r"\.RDC/", r"\.RDM$"], "tags": [r"\bred\b"], "naming": r"^[A-Z]\d{3}_C\d{3}_\w+_\d{3}\.R3D$|^[A-Z]\d{3}_C\d{3}_\w+\.R3D$",
     "joins": [RED_SEG], "sidecars": {".rmd": "clip metadata"}, "camera_wav": False, "thumb": "video", "preview": "video", "fields": r"^(?P<camera>[A-Z])(?P<reel>\d{3})_C(?P<clip>\d{3})_",
     "model_from": "tags", "evidence": {"segments": "vendor doc", "detect": "unverified"}, "note": "A long RED clip is stored as _001.R3D, _002.R3D ... segments inside the clip's .RDC folder."},
    {"id": "bmd", "name": "Blackmagic (BRAW / ProRes)", "folders": [], "files": [], "tags": [r"blackmagic"], "naming": r"^[A-Z]\d{3}_\d{8}_C\d{3}\.braw$|^Blackmagic.*\.(braw|mov)$",
     "joins": [], "sidecars": {}, "camera_wav": False, "thumb": "video", "preview": "video", "fields": r"^(?P<reel>[A-Z]\d{3})_(?P<date>\d{8})_C(?P<clip>\d{3})", "model_from": "tags", "evidence": {"detect": "unverified"}, "note": "No chaptering; audio is inside the BRAW (needs the Blackmagic SDK to read)."},
    {"id": "arri", "name": "ARRI", "folders": ["ARRI"], "files": [], "tags": [r"arri"], "naming": r"^[A-Z]\d{3}C\d{3}_\d{6}_R[0-9A-Z]{3,4}",
     "joins": [], "sidecars": {}, "camera_wav": False, "thumb": "video", "preview": "video", "fields": r"^(?P<camera>[A-Z])(?P<reel>\d{3})C(?P<clip>\d{3})_(?P<date>\d{6})", "model_from": "tags", "evidence": {"detect": "unverified"}, "note": "Camera letter, reel and clip number are in the name."},
    {"id": "iphone", "name": "iPhone", "needs_marker": True, "folders": [], "files": [r"(^|/)DCIM/\d{3}APPLE/"], "tags": [r"apple|iphone"], "naming": r"^IMG_\d{4}\.(MOV|MP4)$",
     "joins": [], "sidecars": {".aae": "edit sidecar", ".heic": "photo"}, "camera_wav": False, "thumb": "video", "preview": "video", "fields": r"^IMG_(?P<clip>\d{4})", "model_from": "tags", "evidence": {"detect": "file metadata"},
     "note": "No chaptering. Apple Log / ProRes details are read from the file (transfer, profile, bit depth)."},
]
GENERIC = {"id": "generic", "name": "Unknown camera (generic profile)", "joins": [], "sidecars": {}, "camera_wav": False, "thumb": "video", "preview": "video", "unknown": True, "evidence": {}, "note": "No known pattern: files are handled one by one."}
BY_ID = {p["id"]: p for p in PROFILES}


def _paths(files):
    return [f["rel"] for f in files]


def detect(files, texts=None):
    """files: [{rel, size, tech}] of ONE card; texts: {rel: text} of small marker files (MISC/version.txt). -> {profile, id, name, model, firmware, score, evidence[], unknown}"""
    texts = texts or {}
    rels = _paths(files)
    up = [r.upper() for r in rels]
    names = [os.path.basename(r) for r in rels]
    tagblob = " ".join(" ".join(str(v) for v in ((f.get("tech") or {}).get(k) for k in ("make", "model", "camera", "software", "firmware", "recorder_model")) if v) for f in files).lower()
    best, best_s, best_ev = None, 0, []
    for p in PROFILES:
        s, ev = 0, []
        for fo in p["folders"]:
            if any(u.startswith(fo.upper() + "/") for u in up):
                s += 3; ev.append("folder %s" % fo)
        for rx in p["files"]:
            hit = next((r for r in rels if re.search(rx, r, re.I)), None)
            if hit:
                s += 3; ev.append("marker file %s" % hit)
        for rx in p["tags"]:
            if re.search(rx, tagblob):
                s += 2; ev.append("file metadata mentions %s" % rx.strip("\\b"))
        nm = re.compile(p["naming"], re.I)
        n = sum(1 for x in names if nm.search(x))
        if n and p.get("needs_marker") and not s:        # IMG_0001.MOV is also how many other cameras name files: a name alone never makes a profile that needs a marker
            n = 0
        if n:
            s += 1; ev.append("%d file name(s) follow the %s convention" % (n, p["name"]))
        if s > best_s:
            best, best_s, best_ev = p, s, ev
    model = fw = None
    vt = next((t for r, t in texts.items() if r.upper().endswith("MISC/VERSION.TXT")), None)
    if vt:
        try:
            j = json.loads(vt)
            model, fw = j.get("camera type"), j.get("firmware version")
        except ValueError:
            m = re.search(r'"camera type"\s*:\s*"([^"]+)"', vt)
            model = m.group(1) if m else None
            m = re.search(r'"firmware version"\s*:\s*"([^"]+)"', vt)
            fw = m.group(1) if m else None
    if not model:
        for f in files:
            t = f.get("tech") or {}
            model = model or (t.get("model") if t.get("model") else None) or (t.get("camera") if t.get("camera") and not str(t["camera"]).lower().startswith("lavf") else None)
            fw = fw or t.get("firmware")
    if best is None:
        return {"profile": GENERIC, "id": "generic", "name": GENERIC["name"], "model": None, "firmware": None, "score": 0, "evidence": [], "unknown": True}
    return {"profile": best, "id": best["id"], "name": best["name"], "model": model, "firmware": fw, "score": best_s, "evidence": best_ev, "unknown": False}


def title(d):
    if d["unknown"]:
        return "Unknown pattern: handled one file at a time"
    nm = d["name"] if not d.get("model") or d["name"].lower() in str(d["model"]).lower() else "%s %s" % (d["name"], d["model"])
    return "%s%s" % (nm, (" (fw %s)" % d["firmware"]) if d.get("firmware") else "")


def summary(job_id):
    """The one line the card and its clips show: Detected: GoPro HERO12 Black (fw ...) · chapters joined: 4 takes from 11 files · 3 camera WAVs linked. {} when never detected."""
    r = db.one("SELECT text FROM event WHERE job_id=? AND kind IN ('camera_profile','camera_unknown') ORDER BY id DESC LIMIT 1", (job_id,))
    if not r:
        return {}
    d = json.loads(r["text"])
    bits = ["Detected: " + d["title"]]
    if d.get("joined_takes"):
        bits.append("chapters joined: %d take%s from %d files" % (d["joined_takes"], "" if d["joined_takes"] == 1 else "s", d["joined_files"]))
    if d.get("flagged"):
        bits.append("%d take(s) to check (%s)" % (len(d["flagged"]), "; ".join(d["flagged"][:2])))
    n = camera_wavs_linked(job_id)
    if n:
        bits.append("%d camera WAV%s linked" % (n, "" if n == 1 else "s"))
    return {"line": " · ".join(bits), "unknown": d.get("unknown", False), "id": d["id"], "title": d["title"], "evidence": d.get("evidence", []), "flagged": d.get("flagged", [])}


def camera_wavs_linked(job_id):
    from . import avsync
    return avsync.camera_wav_count(job_id)


def record(job_id, files, texts=None):
    """Called when a job's clips are (re)built: detect, group into takes, save ONE event so the card and its clips can show it. Unknown cards also keep their evidence."""
    from . import takes
    d = detect(files, texts)
    tk = takes.group(files)
    joined = [t for t in tk if len(t["members"]) > 1]
    flagged = ["%s: %s" % (os.path.basename(t["id"]), "; ".join(t.get("flags") or [t["note"]])) for t in tk if t.get("flags") or (t["note"] and "missing" in t["note"])]
    payload = {"id": d["id"], "title": title(d), "unknown": d["unknown"], "model": d["model"], "firmware": d["firmware"], "evidence": d["evidence"], "joined_takes": len(joined),
               "joined_files": sum(len(t["members"]) for t in joined), "flagged": flagged, "rules": (d["profile"].get("joins") or []), "note": d["profile"].get("note", "")}
    if d["unknown"]:
        payload["saved_evidence"] = {"names": [os.path.basename(f["rel"]) for f in files][:40], "dirs": sorted({os.path.dirname(f["rel"]) for f in files})[:30],
                                     "tags": [{k: (f.get("tech") or {}).get(k) for k in ("make", "model", "camera", "software", "firmware")} for f in files[:3]]}
    last = db.one("SELECT text FROM event WHERE job_id=? AND kind IN ('camera_profile','camera_unknown') ORDER BY id DESC LIMIT 1", (job_id,))
    if not last or json.loads(last["text"]) != payload:
        db.event("camera_unknown" if d["unknown"] else "camera_profile", json.dumps(payload), job_id)
    return payload
