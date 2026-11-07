"""Synthetic clapperboard fixtures for the slate reader: boards drawn with Pillow (printed and handwritten-style, English and Turkish, a digital timecode
slate, an upside-down tail slate) composed over a textless moving background with ffmpeg, plus clips with NO slate (some with decoy text on screen).
Used by tests/test_slate_reader.py and by tests/make_slate_fixtures.py (which writes the sandbox set). Nothing here touches a project drive or a card."""
from __future__ import annotations
import os, random, shutil, subprocess
from PIL import Image, ImageDraw, ImageFont, ImageFilter

FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FONTS = {
    "print": ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
    "print_light": ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
    "hand": ("/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf", 0),
    "marker": ("/System/Library/Fonts/MarkerFelt.ttc", 1),
    "chalk": ("/System/Library/Fonts/Supplemental/Chalkduster.ttf", 0),
    "mono": ("/System/Library/Fonts/Menlo.ttc", 1),
    "typewriter": ("/System/Library/Fonts/Supplemental/AmericanTypewriter.ttc", 1),
}
LABELS = {
    "en": {"prod": "PROD.", "roll": "ROLL", "scene": "SCENE", "shot": "SHOT", "take": "TAKE", "director": "DIRECTOR", "camera": "CAMERA", "dop": "DOP", "date": "DATE"},
    "en_short": {"prod": "PROD", "roll": "ROLL", "scene": "SC", "shot": "SHOT", "take": "TK", "director": "DIR", "camera": "CAM", "dop": "DOP", "date": "DATE"},
    "tr": {"prod": "PROJE", "roll": "ROLL", "scene": "SAHNE", "shot": "PLAN", "take": "ÇEKİM", "director": "YÖNETMEN", "camera": "KAMERA", "dop": "DOP", "date": "TARİH"},
}


def font(kind, size):
    p, i = FONTS[kind]
    try:
        return ImageFont.truetype(p, size, index=i)
    except OSError:
        return ImageFont.truetype(p, size)


def _text(d, xy, s, f, fill, anchor="la"):
    d.text(xy, s, font=f, fill=fill, anchor=anchor)


def board(values, lang="en", hand="marker", ink="marker", layout="cells", w=1200, h=860, dark=False, tilt=0.0, seed=1):
    """A clapperboard. values: dict scene/shot/take/roll/camera/date/prod/director/dop (only keys present are drawn). hand: font of the written values.
    ink: 'marker' (dark ink on a white board) or 'chalk' (white on black). layout: 'cells' (small label, big value under it) or 'inline' (LABEL  value).
    -> RGB image."""
    rnd = random.Random(seed)
    paper, line, label_c, val_c = ((18, 20, 22), (230, 230, 230), (235, 235, 235), (245, 245, 235)) if dark else ((246, 246, 242), (10, 10, 10), (10, 10, 10), (20, 30, 120))
    im = Image.new("RGB", (w, h), paper)
    d = ImageDraw.Draw(im)
    stripe_h = int(h * 0.15)                                         # the clapper sticks
    for k in range(-2, 14):
        x0 = k * w // 10
        d.polygon([(x0, 0), (x0 + w // 10 // 2 + 40, 0), (x0 + w // 10 // 2 - 20, stripe_h), (x0 - 60, stripe_h)], fill=(15, 15, 15) if k % 2 == 0 else (240, 240, 240))
    d.rectangle([0, 0, w - 1, h - 1], outline=line, width=10)
    lab = LABELS[lang]
    # grid rows: (key list, relative height)
    rows = [(["prod"], 0.15), (["roll", "scene", "take"], 0.25), (["director", "camera", "shot"], 0.22), (["date", "dop"], 0.17)]
    y = stripe_h
    top_h = h - stripe_h - 10
    for keys, rel in rows:
        rh = int(top_h * rel)
        cw = (w - 20) // len(keys)
        for n, key in enumerate(keys):
            x = 10 + n * cw
            d.rectangle([x, y, x + cw, y + rh], outline=line, width=5)
            if key not in values and key != "prod":
                _text(d, (x + 14, y + 8), lab[key], font("print", 30), label_c)
                continue
            v = str(values.get(key, ""))
            lf = font("print", 30)
            _text(d, (x + 14, y + 8), lab[key], lf, label_c)
            vf = font(hand, 86 if key in ("scene", "shot", "take", "roll", "camera") else 48)
            if layout == "inline":
                lw = d.textlength(lab[key], font=lf)
                _text(d, (x + 14 + lw + 30, y + rh // 2), v, vf, val_c, "lm")
            else:
                _text(d, (x + cw // 2, y + int(rh * 0.62)), v, vf, val_c, "mm")
        y += rh
    if tilt:
        im = im.rotate(tilt, resample=Image.BICUBIC, expand=True, fillcolor=(40, 40, 40))
    return im.filter(ImageFilter.GaussianBlur(0.8))


def digital(values, w=1280, h=720, tc="10:23:45:12"):
    """A digital slate on a screen: label and value in one monospaced line each, plus a running timecode."""
    im = Image.new("RGB", (w, h), (4, 8, 4))
    d = ImageDraw.Draw(im)
    f, small = font("mono", 78), font("mono", 44)
    y = 80
    for key, name in (("scene", "SCENE"), ("shot", "SHOT"), ("take", "TAKE")):
        if key in values:
            _text(d, (90, y), "%s  %s" % (name, values[key]), f, (90, 255, 120))
            y += 130
    if "roll" in values:
        _text(d, (90, y), "ROLL  %s" % values["roll"], small, (90, 255, 120)); y += 80
    if "camera" in values:
        _text(d, (90, y), "CAM  %s" % values["camera"], small, (90, 255, 120)); y += 80
    _text(d, (90, h - 120), "TC " + tc, font("mono", 70), (255, 200, 60))
    return im


def background(path, dur=24, w=1920, h=1080, fps=25):
    """The moving, textless background plate (no text for the OCR to find)."""
    return ["-f", "lavfi", "-i", "gradients=s=%dx%d:d=%s:r=%d:speed=0.05:c0=0x405060:c1=0x806040:c2=0x203020:c3=0x908070" % (w, h, dur, fps)]


def make_clip(path, dur=24.0, head=None, tail=None, upside_down_tail=False, decoy=None, w=1920, h=1080, fps=25, audio=True, clap=True, codec="h264", boards_dir=None):
    """Write a test clip. head / tail: (PIL image, start s, end s) of the slate held in front of the lens (tail is rotated 180 degrees when upside_down_tail).
    decoy: [(text, start, end)] on-screen text that is NOT a slate (burnt-in subtitles, signs). audio: a quiet room tone plus a clap at the end of each slate."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = boards_dir or os.path.join(os.path.dirname(path), "_boards")
    os.makedirs(tmp, exist_ok=True)
    inputs = background(path, dur, w, h, fps)
    chain, last, n, nin = [], "0:v", 1, 1            # n numbers the filter labels, nin the ffmpeg inputs (the audio is the input after the board images)
    claps = []
    for tag, spec in (("head", head), ("tail", tail)):
        if not spec:
            continue
        img, a, b = spec
        if tag == "tail" and upside_down_tail:
            img = img.rotate(180)
        img = img.copy()
        img.thumbnail((int(w * 0.8), int(h * 0.8)))
        p = os.path.join(tmp, "%s-%s.png" % (os.path.basename(path), tag))
        img.save(p)
        inputs += ["-i", p]
        chain.append("[%s][%d:v]overlay=x=(W-w)/2:y=(H-h)/2:enable='between(t,%s,%s)'[v%d]" % (last, nin, a, b, n))
        last, n, nin = "v%d" % n, n + 1, nin + 1
        claps.append(b)
    for text, a, b in decoy or []:
        chain.append("[%s]drawtext=fontfile=/System/Library/Fonts/Supplemental/Arial Bold.ttf:text='%s':fontcolor=white:fontsize=72:box=1:boxcolor=black@0.5:x=(w-tw)/2:y=h-160:enable='between(t,%s,%s)'[v%d]" % (last, text.replace("'", "’").replace(":", "\\:"), a, b, n))
        last, n = "v%d" % n, n + 1
    args = [FFMPEG, "-v", "error", "-y"] + inputs
    if audio:
        expr = "0.004*random(0)-0.002"
        if clap:
            for c in claps:
                expr += "+if(between(t,%s,%s),0.9*(random(1)-0.5)*exp(-(t-%s)*120),0)" % (c, c + 0.08, c)
        args += ["-f", "lavfi", "-i", "aevalsrc='%s':s=48000:d=%s" % (expr, dur)]
    fc = ";".join(chain) if chain else None
    if fc:
        args += ["-filter_complex", fc, "-map", "[%s]" % last]
    else:
        args += ["-map", "0:v"]
    if audio:
        args += ["-map", "%d:a" % nin]
    vc = {"h264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"], "prores": ["-c:v", "prores_ks", "-profile:v", "1", "-pix_fmt", "yuv422p10le"]}[codec]
    args += vc + (["-c:a", "aac" if codec == "h264" else "pcm_s16le"] if audio else []) + ["-t", str(dur), "-r", str(fps), path]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("ffmpeg: " + r.stderr[-600:])
    return path
