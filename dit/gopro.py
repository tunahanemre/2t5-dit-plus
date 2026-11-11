"""GoPro file naming, grouping and identity: the ONE place that knows how a GoPro card is laid out (reports, clip lists, takes, sound sync all call it).

Where each rule comes from (checked 2026-11-11, say so when you extend it):
  * GoPro's own "GoPro Camera File Naming Convention" article (community.gopro.com, quoted by search results and by a page that credits it):
      GH / GX + chapter(2) + file number(4) .MP4   H = AVC encoding, X = HEVC encoding; GH011234 = first video, GH021234 = 2nd chapter of the SAME video
      GOPR + number .MP4/.JPG   and   GP + chapter(2) + number .MP4   (HD HERO2 to HERO 2018: GOPR1234 is the first chapter, GP011234 the 1st following chapter)
      G + group(3) + number(4) .JPG   burst / time-lapse photo series (G0231111 to G0231120 = one 10-photo burst; the group number is the series)
      GPAAxxxx .JPG   HERO time-lapse photo;   GS_xxxx / GP_xxxx / GPFRxxxx / GPBKxxxx .JPG   MAX / Fusion photos;   GSxxxxxx .360   MAX video
  * GoPro's "What are .thm and .lrv files" article: .THM is the thumbnail of a video, .LRV the low-resolution video; both support GoPro's own apps and are not used on their own.
  * SAMPLE FILE (a real HERO8 Black card, offloaded 2026-11-11): the proxy is GL + the SAME chapter and number as its video (GL018953.LRV); the thumbnail and the
    RAW audio carry the video's own name (GH018953.THM, GH018953.WAV); MISC/version.txt holds "camera type":"HERO8 Black".
  * NOT documented anywhere I could fetch (so written as "sample file" or "unverified"): the .GPR RAW photo uses the photo's own stem; the encoding letter of a
    time-lapse video (GHxxxxxx). These are handled but never decide anything on their own.
Nothing here reads a drive. Pure functions.

API (stable, used by the sound-sync work too):
  parse(name)           -> None or {kind, scheme, encoding, chapter, number, series, ext, stem}
                           kind: video | proxy | thumb | audio | photo | raw | series | video360
  group(files)          -> takes: [{id, members, sidecars, audio, proxies, thumbs, number, encoding, chapters, missing, scheme, label, line, note}]
                           files: [{rel, size?, tech?}] of ONE card
  label(take, seconds)  -> "GoPro 8953 · 3 chapters · 10:58"
  is_camera_audio(name) -> True for the RAW-audio .WAV that belongs to a video take (it is the camera's own sound, never a sound recorder file)
  identity(items)       -> {"maker": "GoPro", "model": "HERO8 Black", "label": "GoPro HERO8 Black", "basis": [...]} or None
"""
from __future__ import annotations
import os, re

_ENC = {"H": "AVC", "X": "HEVC"}
RX = [
    # GH/GX + chapter + number, any of the four sidecar kinds, or GL (low-res proxy of the same chapter/number)
    ("hero", re.compile(r"^G(?P<k>[HXL])(?P<ch>\d{2})(?P<num>\d{4})\.(?P<ext>MP4|LRV|THM|WAV)$", re.I)),
    # older scheme: GOPR<number> is the first chapter, GP<chapter><number> the following ones
    ("legacy", re.compile(r"^GOPR(?P<num>\d{4})\.(?P<ext>MP4|LRV|THM|WAV|JPG|GPR)$", re.I)),
    ("legacy", re.compile(r"^GP(?P<ch>\d{2})(?P<num>\d{4})\.(?P<ext>MP4|LRV|THM|WAV)$", re.I)),
    ("series", re.compile(r"^G(?P<grp>\d{3})(?P<num>\d{4})\.(?P<ext>JPG|GPR)$", re.I)),
    ("tlphoto", re.compile(r"^GPAA(?P<num>\d{4})\.(?P<ext>JPG)$", re.I)),
    ("max", re.compile(r"^(?P<pre>GS_|GP_|GPFR|GPBK)(?P<num>\d{4})\.(?P<ext>JPG)$", re.I)),
    ("max", re.compile(r"^GS(?P<num>\d{6})\.(?P<ext>360)$", re.I)),
]


def parse(name):
    """-> dict or None. `number` is the file number text ('8953'); `chapter` an int (0 = the first chapter of the older scheme, 1.. for GH/GX/GP)."""
    n = os.path.basename(name or "")
    for scheme, rx in RX:
        m = rx.match(n)
        if not m:
            continue
        g = m.groupdict()
        ext = (g.get("ext") or "").upper()
        base = {"scheme": scheme, "encoding": None, "chapter": None, "number": g.get("num"), "series": None, "ext": ext, "stem": os.path.splitext(n)[0].upper()}
        if scheme == "hero":
            k = g["k"].upper()
            base.update(chapter=int(g["ch"]), encoding=_ENC.get(k), kind={"MP4": "video", "LRV": "proxy", "THM": "thumb", "WAV": "audio"}[ext])
            if k == "L" and ext == "MP4":
                return None                                   # GL....MP4 is not a GoPro name the docs or the sample show
        elif scheme == "legacy":
            ch = g.get("ch")
            base.update(chapter=int(ch) if ch else 0, kind={"MP4": "video", "LRV": "proxy", "THM": "thumb", "WAV": "audio", "JPG": "photo", "GPR": "raw"}[ext])
        elif scheme == "series":
            base.update(kind="series" if ext == "JPG" else "raw", series=g["grp"])
        elif scheme == "tlphoto":
            base.update(kind="photo")
        else:
            base.update(kind="video360" if ext == "360" else "photo")
        return base
    return None


def is_camera_audio(name):
    p = parse(name)
    return bool(p and p["kind"] == "audio")


def _chapter_names(vids):
    first, last = os.path.splitext(os.path.basename(vids[0]))[0], os.path.splitext(os.path.basename(vids[-1]))[0]
    return first if first == last else "%s–%s" % (first, last)


def group(files):
    """GoPro takes of ONE card. A take = the same file number in the same folder: its chapters (video), and its proxies, thumbnails and RAW audio.
    Stills with a series number (burst / time-lapse) form a `series` take; single photos stay their own (no take)."""
    vids, side, series = {}, {}, {}
    for f in files:
        p = parse(f["rel"])
        if not p:
            continue
        d = os.path.dirname(f["rel"])
        if p["kind"] in ("video", "video360"):
            vids.setdefault((d, p["number"]), []).append((p["chapter"] or 0, f["rel"], p))
        elif p["kind"] in ("proxy", "thumb", "audio"):
            side.setdefault((d, p["number"]), []).append((p["kind"], f["rel"]))
        elif p["kind"] == "series":
            series.setdefault((d, p["series"]), []).append((p["number"], f["rel"]))
    out = []
    for (d, num), items in sorted(vids.items()):
        items.sort(key=lambda x: x[0])
        rels = [r for _, r, _ in items]
        chaps = [c for c, _, _ in items]
        legacy = items[0][2]["scheme"] == "legacy"
        lo = min(chaps)
        miss = [c for c in range(lo, max(chaps) + 1) if c not in chaps] if len(chaps) > 1 else []
        sd = side.get((d, num), [])
        pr, th, au = [r for k, r in sd if k == "proxy"], [r for k, r in sd if k == "thumb"], [r for k, r in sd if k == "audio"]
        enc = items[0][2]["encoding"]
        bits = [_chapter_names(rels)]
        if au:
            bits.append("RAW audio (WAV)")
        note = "with low-res proxies and thumbnails" if (pr or th) else ""
        out.append({"id": rels[0], "members": rels, "sidecars": [r for _, r in sd], "audio": au, "proxies": pr, "thumbs": th, "number": num, "encoding": enc,
                    "chapters": len(rels), "missing": miss, "scheme": "legacy" if legacy else "hero", "label": "GoPro %s" % num,
                    "line": " · ".join(bits), "note": note, "kind": "chapters" if len(rels) > 1 else "single"})
    for (d, grp), items in sorted(series.items()):
        if len(items) < 2:
            continue
        items.sort()
        rels = [r for _, r in items]
        out.append({"id": rels[0], "members": rels, "sidecars": [], "audio": [], "proxies": [], "thumbs": [], "number": items[0][0], "encoding": None, "chapters": 0, "missing": [],
                    "scheme": "series", "label": "GoPro series %s" % grp, "line": "%d photos (burst or time-lapse)" % len(rels), "note": "", "kind": "series"})
    return out


def _mmss(sec):
    sec = int(round(float(sec or 0)))
    return "%d:%02d:%02d" % (sec // 3600, (sec // 60) % 60, sec % 60) if sec >= 3600 else "%d:%02d" % (sec // 60, sec % 60)


def label(t, seconds=None):
    """'GoPro 8953 · 3 chapters · 10:58' (parts left out when unknown)."""
    bits = [t["label"]]
    if t.get("kind") == "series":
        bits.append("%d photos" % len(t["members"]))
    elif t.get("chapters", 0) > 1:
        bits.append("%d chapters" % t["chapters"])
    if seconds:
        bits.append(_mmss(seconds))
    return " · ".join(bits)


_MODEL = re.compile(r'"camera type"\s*:\s*"([^"]+)"', re.I)


def model_from_version_txt(text):
    m = _MODEL.search(text or "")
    return m.group(1).strip() if m else None


def full_name(model):
    m = (model or "").strip()
    return m if not m or m.lower().startswith("gopro") else "GoPro " + m


def identity(items):
    """items: the card's stored evidence rows [{kind, field, value, source}]. A GoPro is recognised by its OWN files, in this order of weight:
    the camera type in MISC/version.txt, the encoder name in the clip metadata ('GoPro AVC encoder'), the GoPro names and the 100GOPRO folder. A folder or generic naming
    guess for another maker (Canon EOS, DJI, a sound recorder ...) never outweighs them. -> {maker, model, label, basis[], overruled[]} or None."""
    items = items or []
    model, basis = None, []
    for e in items:
        if e.get("kind") == "sidecar" and e.get("field") == "model" and "VERSION.TXT" in str(e.get("source", "")).upper():
            if re.match(r"^\s*HERO|^\s*MAX|^\s*GOPRO|^\s*FUSION", str(e.get("value", "")), re.I):
                model = model or full_name(e["value"])
                basis.append("camera type “%s” in %s" % (e["value"], e["source"]))
    enc = [e for e in items if e.get("kind") == "clip-meta" and e.get("field") == "camera" and "gopro" in str(e.get("value", "")).lower()]
    if enc:
        basis.append("clip metadata says “%s” in %d clip%s" % (enc[0]["value"], len(enc), "" if len(enc) == 1 else "s"))
    named = [e for e in items if e.get("kind") == "folder/naming" and "gopro" in str(e.get("value", "")).lower()]
    if named:
        basis.append("GoPro file names under %s" % named[0]["source"])
    if not model and not enc:
        return None
    if not (model or enc or named):
        return None
    over = [e for e in items if e.get("kind") == "folder/naming" and "gopro" not in str(e.get("value", "")).lower()]
    return {"maker": "GoPro", "model": (model or "")[6:] if model else None, "label": model or "GoPro", "basis": basis,
            "confident": bool(model and (enc or named)),                       # the model from the card's own sidecar AND the clip metadata or the GoPro names agree: enough to add the camera by itself
            "overruled": ["%s (from %s)" % (e["value"], e["source"]) for e in over]}
