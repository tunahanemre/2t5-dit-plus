"""File categories for the report summary and the shooting-day statistics (our own rules, nothing copied):
video / audio / sidecar / document / transcoded, decided from the file name, its folder and, when known, the probed streams."""
from __future__ import annotations
import os
from . import meta

AUDIO_EXT = {".wav", ".mp3", ".aac", ".m4a", ".bwf", ".aif", ".aiff", ".flac", ".caf"}
DOC_EXT = {".pdf", ".txt", ".rtf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".html", ".htm", ".md", ".pages", ".numbers", ".odt"}
PROXY_DIRS = {"proxy", "proxies", "transcoded", "transcodes", "clip_proxy", "sub", "lrv_proxy"}
PROXY_EXT = {".lrv"}
ORDER = [("video", "Source Video Clips"), ("audio", "Audio Clips"), ("sidecar", "Sidecar Files"), ("document", "Documents"), ("transcoded", "Transcoded Clips")]
KINDS = [k for k, _ in ORDER]


def category(rel, tech=None):
    ext = os.path.splitext(rel)[1].lower()
    parts = [p.lower() for p in rel.replace("\\", "/").split("/")[:-1]]
    base = os.path.basename(rel).lower()
    if ext in PROXY_EXT or any(p in PROXY_DIRS for p in parts) or "_proxy" in base:
        return "transcoded"
    if ext in DOC_EXT:
        return "document"
    if ext in AUDIO_EXT and not (tech or {}).get("width"):
        return "audio"
    if (tech or {}).get("width") or (meta.is_media(rel) and ext not in AUDIO_EXT):
        return "video"
    if tech and tech.get("readable") and not tech.get("width") and tech.get("audio"):
        return "audio"
    return "sidecar"


def is_audio_clip(tech, rel=""):
    return category(rel, tech) == "audio"


def summary_rows(files, hide_empty=False):
    """files: [{rel, size, duration, tech}] -> table rows [label, clips, duration, size] + the All Files row."""
    from . import reports
    acc = {k: [0, 0.0, 0] for k in KINDS}
    for f in files:
        k = category(f["rel"], f.get("tech"))
        a = acc[k]
        a[0] += 1; a[1] += float((f.get("tech") or {}).get("duration") or f.get("duration") or 0); a[2] += f.get("size") or 0
    rows = []
    for k, label in ORDER:
        n, d, s = acc[k]
        if n or not hide_empty:
            rows.append([label, n, reports._dur(d) if d else "", reports._fmt_b(s)])
    rows.append(["All Files", sum(a[0] for a in acc.values()), reports._dur(sum(a[1] for a in acc.values() if True)) if any(a[1] for a in acc.values()) else "",
                 reports._fmt_b(sum(a[2] for a in acc.values()))])
    return rows, acc
