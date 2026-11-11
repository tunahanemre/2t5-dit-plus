"""GoPro file naming, in ONE place (fix/sync-zoom-window-token, 2026-11-11; the same rules fix/report-house-style teaches the reports: if that branch lands its own parser, fold the two here).
GH = AVC (H.264), GX = HEVC, then the CHAPTER (2 digits) and the FILE NUMBER (4 digits): GH018953.MP4 is chapter 01 of take 8953, GH028953.MP4 chapter 02 of the same take.
Sidecars: GL<chapter><number>.LRV = low-res proxy, .THM = thumbnail, .WAV = the camera's own RAW audio (Protune), recorded with the picture and sample-aligned with it.
Older HERO naming (GOPR1234.MP4, GP011234.MP4) is the same idea: GOPR = chapter 1, GPnn = chapter nn."""
from __future__ import annotations
import os, re

_NEW = re.compile(r"^G(?P<c>[HXL])(?P<chap>\d{2})(?P<num>\d{4})$", re.I)
_OLD = re.compile(r"^(?:GOPR(?P<n1>\d{4})|GP(?P<chap>\d{2})(?P<n2>\d{4}))$", re.I)
CODEC = {"H": "AVC", "X": "HEVC", "L": "proxy"}
KIND = {".mp4": "video", ".lrv": "proxy", ".thm": "thumbnail", ".wav": "raw-audio", ".jpg": "photo", ".gpr": "photo"}


def parse(name):
    """-> {codec, chapter, number, kind, stem} for a GoPro file name (a path is fine), or None when it is not one."""
    base = os.path.basename(str(name)); stem, ext = os.path.splitext(base)
    m = _NEW.match(stem)
    if m:
        return {"codec": CODEC[m["c"].upper()], "chapter": int(m["chap"]), "number": m["num"], "kind": KIND.get(ext.lower(), "other"), "stem": stem.upper(), "ext": ext.lower()}
    m = _OLD.match(stem)
    if m:
        return {"codec": "AVC", "chapter": int(m["chap"]) if m["chap"] else 1, "number": m["n1"] or m["n2"], "kind": KIND.get(ext.lower(), "other"), "stem": stem.upper(), "ext": ext.lower()}
    return None


def take_order(names):
    """The chapters of one take in recording order: [(chapter, name)] sorted by chapter number. Names that are not GoPro files are dropped."""
    out = [(p["chapter"], n) for n in names for p in [parse(n)] if p]
    return sorted(out)


def audio_partner(video_name):
    """The RAW-audio WAV that belongs to a chapter by name: GH018953.MP4 -> GH018953.WAV (same folder, same stem)."""
    return os.path.splitext(str(video_name))[0] + ".WAV"
