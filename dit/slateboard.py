"""Slate reader v2, board side: find the clapperboard in a frame, straighten / crop it, split it into its printed cells and give OCR several cleaned-up looks.
Pillow only (no numpy / OpenCV: the DIT runtime does not carry them). The rectangle finder is Vision (tools/dit-slate-ocr.swift --rects); everything else is here.

  frame (full size) -> the board: a Vision quad (perspective-corrected), else the region around the label words the first look found, else the whole frame
        -> upscaled to ~2000+ px wide
        -> orientation (0 / 180; 90 / 270 only when nothing reads)
        -> printed grid lines -> cells (a label sits at a cell's top/left, the value is the rest of the cell, often big handwriting)
        -> looks: grey, marker ink (red / blue / black by channel difference), binarised.  An ink look has no printed labels, so the labels of the grey look are put back
        -> OCR (language correction off) -> slateparse.parse_cells / parse_frame -> one reading per (frame, board, look)
The votes across looks and frames happen in slatereader.decide()."""
from __future__ import annotations
import io, logging, time
from PIL import Image, ImageChops, ImageFilter, ImageOps

from . import slateparse

log = logging.getLogger("dit.slate")
OUT_W = 2200                    # the board's long side after straightening
MIN_W = 1800                    # a cropped region is scaled up to at least this wide
MAX_CELLS = 24
LINE_OFFSET = 1000              # line ids of a second OCR result merged into the first


# ------------------------------------------------------------------------------------------------------ geometry
def _solve(a, b):
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-9:
            return None
        m[c], m[p] = m[p], m[c]
        for r in range(c + 1, n):
            f = m[r][c] / m[c][c]
            for k in range(c, n + 1):
                m[r][k] -= f * m[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][k] * x[k] for k in range(r + 1, n))) / m[r][r]
    return x


def perspective_coeffs(src_quad, w, h):
    """Coefficients for Image.transform(PERSPECTIVE): output (w,h) rectangle <- src_quad [TL,TR,BR,BL] in source pixels."""
    dst = [(0, 0), (w, 0), (w, h), (0, h)]
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src_quad):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        b.append(u)
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        b.append(v)
    return _solve(a, b)


def _dist(p, q):
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5


def _grow(q, k):
    cx, cy = sum(p[0] for p in q) / 4, sum(p[1] for p in q) / 4
    return [(cx + (p[0] - cx) * k, cy + (p[1] - cy) * k) for p in q]


def _area(q):
    return abs(sum(q[i][0] * q[(i + 1) % 4][1] - q[(i + 1) % 4][0] * q[i][1] for i in range(4))) / 2


def pick_quads(rects, w, h, limit=2):
    """Vision rectangles (fractions) -> up to `limit` board candidates in pixels [TL,TR,BR,BL]: big enough, plausible, not copies of each other."""
    out = []
    for r in rects or []:
        q = [(r["q"][i] * w, r["q"][i + 1] * h) for i in range(0, 8, 2)]
        ar = _area(q) / float(w * h)
        if ar < 0.12 or ar > 0.97:
            continue
        out.append((ar * (0.5 + 0.5 * r.get("c", 0)), q))
    out.sort(key=lambda z: -z[0])
    keep = []
    for _, q in out:
        cx, cy = sum(p[0] for p in q) / 4, sum(p[1] for p in q) / 4
        if any(abs(cx - k[1]) < 0.12 * w and abs(cy - k[2]) < 0.12 * h for k in keep):
            continue
        keep.append((q, cx, cy))
        if len(keep) >= limit:
            break
    return [k[0] for k in keep]


def straighten(img, quad, grow=1.04, out_w=OUT_W):
    """Perspective-correct a board quad into an upright landscape rectangle, scaled so the long side is ~out_w (at least what the source detail needs)."""
    q = _grow(quad, grow)
    wd, ht = (_dist(q[0], q[1]) + _dist(q[3], q[2])) / 2, (_dist(q[0], q[3]) + _dist(q[1], q[2])) / 2
    if ht > wd * 1.15:                                           # the board is turned a quarter: make its long side horizontal
        q = [q[3], q[0], q[1], q[2]]
        wd, ht = ht, wd
    ratio = max(0.4, min(3.0, wd / max(ht, 1.0)))
    W = int(max(MIN_W, min(out_w, wd * 2.2)))
    H = int(W / ratio)
    co = perspective_coeffs(q, W, H)
    if not co:
        return None
    return img.transform((W, H), Image.PERSPECTIVE, co, Image.BICUBIC)


def roi_from_obs(obs, grow=(0.35, 0.3, 1.2)):
    """The region of the frame (fractions x0,y0,x1,y1) around the label words an earlier look found: a board's values sit below and beside its labels."""
    ws = []
    for o in obs or []:
        lb = slateparse.label_of(o["t"])
        if lb and lb[0] != "_other":
            ws.append(o)
    if not ws:
        return None
    x0, y0 = min(o["x"] for o in ws), min(o["y"] for o in ws)
    x1, y1 = max(o["x"] + o["w"] for o in ws), max(o["y"] + o["h"] for o in ws)
    bw, bh = max(x1 - x0, 0.06), max(y1 - y0, 0.04)
    return (max(0.0, x0 - grow[0] * bw), max(0.0, y0 - grow[1] * bh - 0.02), min(1.0, x1 + grow[0] * bw), min(1.0, y1 + grow[2] * bh + 0.03))


def crop_roi(img, roi):
    W, H = img.size
    c = img.crop((int(roi[0] * W), int(roi[1] * H), int(roi[2] * W), int(roi[3] * H)))
    if c.size[0] < MIN_W:
        k = MIN_W / float(c.size[0])
        c = c.resize((MIN_W, int(c.size[1] * k)), Image.LANCZOS)
    return c


# ------------------------------------------------------------------------------------------------------ looks
def _otsu(g):
    h = g.histogram()
    tot = sum(h)
    sm = sum(i * v for i, v in enumerate(h))
    sb, wb, best, thr = 0.0, 0, 0.0, 128
    for t in range(256):
        wb += h[t]
        if not wb:
            continue
        wf = tot - wb
        if not wf:
            break
        sb += t * h[t]
        mb, mf = sb / wb, (sm - sb) / wf
        v = wb * wf * (mb - mf) ** 2
        if v > best:
            best, thr = v, t
    return thr


def polarity(img):
    """True when the board is dark (chalk / black board): its grey is inverted so ink is always dark on light."""
    g = img.convert("L").resize((64, 64), Image.BILINEAR)
    return (sum(i * v for i, v in enumerate(g.histogram())) / 4096.0) < 105


def looks(img, dark=None):
    """-> [(name, 'L' image)]: grey first, then marker ink (red / blue / dark, whichever stands out), binarised (+ the un-inverted grey on a dark board). Ink is dark on white."""
    dark = polarity(img) if dark is None else dark
    g0 = img.convert("L")
    g = ImageOps.invert(g0) if dark else g0
    out = [("gray", ImageOps.autocontrast(g, cutoff=2))]
    r, gg, b = img.split()
    if dark:
        out.append(("orig", ImageOps.autocontrast(g0, cutoff=2)))               # chalk: also the board the way it is (light text on dark)
    else:
        out.append(("dark", ImageOps.autocontrast(ImageChops.darker(ImageChops.darker(r, gg), b), cutoff=4)))          # black marker / pen: the darkest channel
        best = None
        for name, ch in (("red", ImageChops.subtract(r, ImageChops.lighter(gg, b))), ("blue", ImageChops.subtract(b, ImageChops.lighter(r, gg)))):
            sig = sum(ch.resize((128, 128)).histogram()[40:]) / 16384.0
            if 0.004 <= sig <= 0.07 and (best is None or sig > best[0]):                  # more than ~7 % coloured is a coloured board frame, not marker ink
                best = (sig, name, ch)
        if best:
            out.append(("ink-" + best[1], ImageOps.autocontrast(ImageOps.invert(best[2]), cutoff=1)))
    base = out[0][1]
    thr = _otsu(base)
    out.append(("bin", base.point(lambda v, t=thr: 255 if v > t else 0)))
    return out


def jpeg(img, q=90):
    bio = io.BytesIO()
    img.convert("L" if img.mode == "L" else "RGB").save(bio, "JPEG", quality=q)
    return bio.getvalue()


def _merge(label_obs, other_obs):
    """An ink look shows handwriting only: add the printed label words of the grey look back, so the parser can pair labels and values by position."""
    keep = [o for o in label_obs if slateparse.label_of(o["t"])]
    return keep + [dict(o, l=o.get("l", 0) + LINE_OFFSET) for o in other_obs]


# ------------------------------------------------------------------------------------------------------ grid
def _runs(row, tol=3):
    best, bs, cur, cs, gap = 0, 0, 0, 0, 0
    for i, v in enumerate(row):
        if v:
            if cur == 0:
                cs = i
            cur += 1 + gap
            gap = 0
            if cur > best:
                best, bs = cur, cs
        elif cur:
            gap += 1
            if gap > tol:
                cur, gap = 0, 0
    return best, bs


def _cluster(vals, gap=4):
    out, cur = [], []
    for v in vals:
        if cur and v - cur[-1] > gap:
            out.append(cur)
            cur = []
        cur.append(v)
    if cur:
        out.append(cur)
    return [(c[0] + c[-1]) / 2.0 for c in out]


def grid_cells(gray, work_w=800):
    """Printed grid of a straightened board (grey, ink dark on light) -> [(x0, y0, x1, y1)] in the image's own pixels, or [] when there is no usable grid.
    Horizontal lines are long dark runs across rows; inside each band between two of them, vertical lines are long dark runs down columns."""
    W, H = gray.size
    s = work_w / float(W)
    w, h = work_w, max(8, int(H * s))
    g = gray.resize((w, h), Image.BILINEAR)
    local = g.filter(ImageFilter.GaussianBlur(14))
    thin = ImageChops.subtract(local, g).point(lambda v: 255 if v > 34 else 0)           # thin dark things (lines, strokes) on a lighter neighbourhood
    px = thin.tobytes()
    rows = [px[y * w:(y + 1) * w] for y in range(h)]
    hy = []
    for y, rw in enumerate(rows):
        ln, st = _runs(rw)
        if ln >= 0.36 * w:
            hy.append(y)
    lines = _cluster(hy, 5)
    ys = [0.0] + [y for y in lines if 0.03 * h < y < 0.97 * h] + [float(h)]
    cells = []
    for a, b in zip(ys, ys[1:]):
        if b - a < 0.045 * h:
            continue
        y0, y1 = int(a) + 3, int(b) - 3
        if y1 - y0 < 6:
            continue
        cols = []
        for x in range(w):
            colb = bytes(px[y * w + x] for y in range(y0, y1))
            ln, _ = _runs(colb, 3)
            if ln >= 0.62 * (y1 - y0):
                cols.append(x)
        xs = [0.0] + [x for x in _cluster(cols, 4) if 0.04 * w < x < 0.96 * w] + [float(w)]
        for c, d in zip(xs, xs[1:]):
            if d - c < 0.05 * w:
                continue
            cells.append((int(c / s), int(a / s), int(d / s), int(b / s)))
    if len(cells) < 2 or len(cells) > MAX_CELLS:
        return []
    return cells


def _grid_ok(cells, obs, size):
    """A grid is believed when no cell holds two different label families and at least two cells hold a label."""
    W, H = size
    holding = 0
    for (x0, y0, x1, y1) in cells:
        fams = set()
        for o in obs or []:
            lb = slateparse.label_of(o["t"])
            cx, cy = (o["x"] + o["w"] / 2) * W, (o["y"] + o["h"] / 2) * H
            if lb and lb[0] not in ("_other", "tc") and x0 <= cx <= x1 and y0 <= cy <= y1:
                fams.add(lb[0])
        if len(fams) >= 2:
            return False
        holding += 1 if fams else 0
    return holding >= 2


def virtual_cells(obs, size, max_n=14):
    """No printed grid found: one cell per label word, cut from the label's own top-left corner to the next label on its row (right) and the next label below it (bottom).
    The value is then 'the rest of that cell', the same as with a real grid, and the cell is read alone at full detail."""
    W, H = size
    labs = []
    for o in obs or []:
        lb = slateparse.label_of(o["t"])
        if lb and lb[0] != "tc" and o["h"] < 0.15:
            labs.append(dict(o, cx=o["x"] + o["w"] / 2, cy=o["y"] + o["h"] / 2, r=o["x"] + o["w"], b=o["y"] + o["h"]))
    labs.sort(key=lambda z: (z["y"], z["x"]))
    out = []
    for L in labs[:max_n]:
        x0, y0 = max(0.0, L["x"] - 0.012), max(0.0, L["y"] - 0.006)
        right = [o for o in labs if o is not L and abs(o["cy"] - L["cy"]) < 0.8 * max(o["h"], L["h"]) and o["x"] > L["r"] - 0.2 * L["w"]]
        x1 = min(o["x"] for o in right) - 0.004 if right else min(1.0, L["x"] + max(4 * L["w"], 0.22))
        below = [o for o in labs if o is not L and o["y"] > L["b"] - 0.2 * L["h"] and abs(o["cy"] - L["cy"]) >= 0.8 * max(o["h"], L["h"])
                 and min(x1, o["r"]) - max(x0, o["x"]) >= 0.3 * min(x1 - x0, o["w"])]
        y1 = min(o["y"] for o in below) - 0.004 if below else min(1.0, L["b"] + 8 * L["h"] + 0.02)
        if x1 - x0 < 0.05 or y1 - y0 < 0.04:
            continue
        out.append((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)))
    return out


def value_crop(im, rect, lbox, target_h=260):
    """The handwriting of one cell on its own: the cell's area under its label, cut tight round the ink and scaled so the writing is ~target_h px tall on a white page.
    Vision reads a lone big numeral far better there than inside a cell crop full of blank space and printed lines. None when the cell has no ink (a blank cell)."""
    c = crop_cell(im, rect)
    W, H = c.size
    y0 = min(H - 20, int((lbox["y"] + lbox["h"]) * H) + 3) if lbox else int(0.2 * H)
    area = c.crop((int(0.025 * W), y0, int(0.975 * W), int(0.965 * H))).convert("L")
    if area.size[0] < 20 or area.size[1] < 20:
        return None
    thr = _otsu(area)
    mask = area.point(lambda v, t=thr: 255 if v < t * 0.78 else 0)
    bb = mask.getbbox()
    aw, ah = area.size
    if not bb or (bb[2] - bb[0]) * (bb[3] - bb[1]) < 0.006 * aw * ah or bb[3] - bb[1] < 0.06 * ah:
        return None
    pad = max(8, int(0.12 * max(bb[2] - bb[0], bb[3] - bb[1])))
    box = (max(0, bb[0] - pad), max(0, bb[1] - pad), min(aw, bb[2] + pad), min(ah, bb[3] + pad))
    t = area.crop(box)
    k = target_h / float(max(t.size[1], 1))
    k = max(0.35, min(k, 4.0))
    t = t.resize((max(8, int(t.size[0] * k)), max(8, int(t.size[1] * k))), Image.LANCZOS)
    page = Image.new("L", (t.size[0] + 80, t.size[1] + 80), 255)
    page.paste(t, (40, 40))
    return page


def crop_cell(img, rect, inset=0.012, min_h=220):
    x0, y0, x1, y1 = rect
    dx, dy = int((x1 - x0) * inset) + 4, int((y1 - y0) * inset) + 4
    c = img.crop((x0 + dx, y0 + dy, max(x0 + dx + 8, x1 - dx), max(y0 + dy + 8, y1 - dy)))
    if c.size[1] < min_h:
        k = min_h / float(c.size[1])
        c = c.resize((int(c.size[0] * k), min_h), Image.LANCZOS)
    return c


# ------------------------------------------------------------------------------------------------------ one frame
def read_frame(jpeg_bytes, ocr_fn, rects_fn, stats, deadline=None, quarter=True, hint_obs=None, cells_on=True):
    """One frame (full size) -> list of readings [{"parsed", "look", "method", "rot", "kind"}]. `ocr_fn(list of jpeg, minh)` and `rects_fn(jpeg)` are the Vision helpers.
    Boards tried: a Vision quad (straightened), the region around the labels a first look found (`hint_obs`), the whole frame when neither exists."""
    img = Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")
    W, H = img.size
    cands = []
    quads = pick_quads(rects_fn(jpeg_bytes), W, H) if rects_fn else []
    for q in quads:
        b = straighten(img, q)
        if b is not None:
            cands.append(("quad", b, None))
    roi = roi_from_obs(hint_obs)
    if roi and not cands:
        cands.append(("roi", crop_roi(img, roi), None))
    if not cands:
        cands.append(("frame", img if max(W, H) >= MIN_W else img.resize((MIN_W, int(H * MIN_W / W)), Image.LANCZOS), None))
    readings = []
    for kind, board, _ in cands:
        if deadline and time.time() > deadline:
            break
        readings += _read_board(board, kind, ocr_fn, stats, deadline, quarter, cells_on and kind == "quad")
    return readings


def _value_reads(lk, cells, gray_cells, ocr_fn, stats, deadline, rot, kind):
    """The handwriting of every cell that has a scene / shot / take label, cut tight and read on its own, per look -> one reading per look."""
    words = []
    for i, rl in gray_cells.items():
        up = next((r["obs"] for r in rl if r["turn"] == 0), [])
        for o in up:
            lb = slateparse.label_of(o["t"])
            if lb and lb[0] != "_other":
                words.append((i, o, lb[0], slateparse.is_slate_word(o["t"])))
    fams = {f for _, _, f, _ in words}
    true_shot = any(f == "shot" and not sl for _, _, f, sl in words)
    labs = {}
    for i, o, f, sl in words:
        if f in slateparse.CORE and not (f == "shot" and sl and true_shot) and i not in labs:
            labs[i] = (f, o)
    if not labs or (deadline and time.time() > deadline):
        return []
    jobs = []
    for name, im in lk:
        if name in ("bin", "orig"):
            continue
        for i, (f, o) in labs.items():
            vc = value_crop(im, cells[i], o)
            if vc is not None:
                jobs.append((name, f, vc))
    res = []
    for lo in range(0, len(jobs), 24):
        res += ocr_fn([jpeg(c) for _, _, c in jobs[lo:lo + 24]], 0.08)
        stats["ocr_calls"] = stats.get("ocr_calls", 0) + 1
    by = {}
    for (name, f, _), obs in zip(jobs, res):
        r = slateparse._cell_value(f, slateparse._items(obs))
        if r:
            by.setdefault(name, {}).setdefault(f, {"v": r[0], "conf": round(0.88 * (0.9 if r[1] else 1.0), 2), "how": "val"})
    return [{"parsed": {"fields": fl, "is_slate": len(fams - {"tc"}) >= 2, "families": len(fams), "labels": sorted(fams), "score": 1.0, "text": "", "try_flip": False},
             "look": name, "method": "val", "rot": rot, "kind": kind, "obs": []} for name, fl in by.items()]


def _read_board(board, kind, ocr_fn, stats, deadline, quarter, with_cells):
    out, best_rot, best_n = [], 0, -1
    dark = polarity(board)
    for rot in (0, 180, 90, 270):
        if rot in (90, 270) and (best_n >= 1 or not quarter):
            break
        b = board if rot == 0 else board.rotate(rot, expand=True)
        lk = looks(b, dark)
        obs = ocr_fn([jpeg(lk[0][1])], 0.012)[0]
        stats["ocr_calls"] = stats.get("ocr_calls", 0) + 1
        p = slateparse.parse_frame(obs)
        out.append({"parsed": p, "look": "gray", "method": "board", "rot": rot, "kind": kind, "obs": obs})
        if p["families"] > best_n:
            best_rot, best_n = rot, p["families"]
        if rot == 0 and p["is_slate"] and not p["try_flip"]:
            break                                                  # reads upright, no need to look at it the other way up
        if rot == 180 and best_n >= 2:
            break
    if best_n < 1:
        return [o for o in out if o["parsed"]["families"] >= 1]
    out = [o for o in out if o["rot"] == best_rot]
    gray_obs = out[0]["obs"]
    b = board if best_rot == 0 else board.rotate(best_rot, expand=True)
    lk = looks(b, dark)
    rest = lk[1:]
    if rest and not (deadline and time.time() > deadline):
        res = ocr_fn([jpeg(im) for _, im in rest], 0.012)
        stats["ocr_calls"] = stats.get("ocr_calls", 0) + 1
        for (n, _), obs in zip(rest, res):
            merged = _merge(gray_obs, obs) if n.startswith("ink") else obs
            out.append({"parsed": slateparse.parse_frame(merged), "look": n, "method": "board", "rot": best_rot, "kind": kind, "obs": obs})
    cells = grid_cells(lk[0][1]) if with_cells else []
    if cells and not _grid_ok(cells, gray_obs, lk[0][1].size):
        cells = []                                                 # a found "cell" holds several labels: the lines were not the board's grid (thick / coloured rules, glare)
    method = "cell"
    if not cells:
        cells = virtual_cells(gray_obs, lk[0][1].size)
        method = "vcell"
    stats["cells"] = max(stats.get("cells", 0), len(cells))
    if cells and not (deadline and time.time() > deadline):
        jobs = []                                                 # (look name, cell index, crop, turn)
        for name, im in lk:
            for i, rc in enumerate(cells):
                jobs.append((name, i, crop_cell(im, rc), 0))
        for i, rc in enumerate(cells):                            # a tall narrow cell: a vertical label written up the side; read it turned both ways (only labels are used)
            if (rc[3] - rc[1]) > 1.8 * (rc[2] - rc[0]):
                c = crop_cell(lk[0][1], rc)
                for ang in (90, 270):
                    jobs.append(("gray", i, c.rotate(ang, expand=True), ang))
        res = []
        for lo in range(0, len(jobs), 24):
            res += ocr_fn([jpeg(c) for _, _, c, _ in jobs[lo:lo + 24]], 0.02)
            stats["ocr_calls"] = stats.get("ocr_calls", 0) + 1
            if deadline and time.time() > deadline:
                break
        by = {}
        for (name, i, _, turn), obs in zip(jobs, res):
            by.setdefault(name, {}).setdefault(i, []).append({"obs": obs, "turn": turn})
        gray_cells = by.get("gray", {})
        for name, cellobs in by.items():
            reads = []
            for i, rl in sorted(cellobs.items()):
                if name.startswith("ink"):              # an ink cell: its words + the printed labels of the grey cell
                    g_up = next((r["obs"] for r in gray_cells.get(i, []) if r["turn"] == 0), [])
                    rl = [{"obs": _merge(g_up, rl[0]["obs"]), "turn": 0}] + [r for r in gray_cells.get(i, []) if r["turn"] != 0]
                reads.append({"i": i, "rect": cells[i], "reads": rl})
            out.append({"parsed": slateparse.parse_cells(reads), "look": name, "method": method, "rot": best_rot, "kind": kind, "cells": len(cells),
                        "obs": [dict(o, l=r["i"]) for r in reads for o in r["reads"][0]["obs"]]})          # kept for the debug view (words per cell index = line)
        out += _value_reads(lk, cells, gray_cells, ocr_fn, stats, deadline, best_rot, kind)
    return out
