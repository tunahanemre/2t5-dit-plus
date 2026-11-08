"""Before / after result cards for the slate reader (Pillow), same look as make_result_images.py, plus the hand-labelled truth under each card.
usage: make_cards_v2.py OUT_DIR TAG MANIFEST_DIR clip [clip ...]      env DIT_CODE = the code to measure (before = the old checkout, after = this one), DIT_SLATE_OCR
Writes OUT_DIR/<clip>-<TAG>.png. A slate that was found but not read well enough shows "Slate found, couldn't read" (nothing was written)."""
from __future__ import annotations
import io, json, os, sys
CODE = os.environ.get("DIT_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image, ImageDraw
from dit import meta, slatereader as R
import slate_fixtures as F


def fills(res):
    if not res:
        return {}
    if "fill" in res:
        return res["fill"]
    return {k: v for k, v in res["parsed"]["fields"].items() if k in ("scene", "shot", "take")}


def card(path, out, tag, truth):
    res = R.read_clip(path, meta.probe(path))
    W, H = 1760, 600
    im = Image.new("RGB", (W, H), (24, 26, 30))
    d = ImageDraw.Draw(im)
    title, small, big = F.font("print", 30), F.font("print_light", 22), F.font("print", 46)
    d.text((24, 16), "%s  (%s)" % (os.path.basename(path), tag), font=title, fill=(235, 235, 235))
    fill = fills(res)
    if res:
        fr = res["frame"]
        pic = Image.open(io.BytesIO(fr["jpeg"])).convert("RGB")
        if fr["upside_down"]:
            pic = pic.rotate(180)
        pic.thumbnail((900, 480))
        im.paste(pic, (24, 60))
    x = 960
    if not res:
        d.text((x, 80), "no slate found: nothing written", font=big, fill=(200, 200, 200))
    else:
        fr = res["frame"]
        where = "%s of the clip, %.1f s%s" % ("end" if fr["region"] == "tail" else "start", fr["t"], ", board upside down" if fr["upside_down"] else "")
        if res.get("unread") or not fill:
            d.text((x, 66), "Slate found at the " + where, font=small, fill=(150, 190, 255))
            d.text((x, 120), "Slate found,", font=big, fill=(255, 205, 120))
            d.text((x, 176), "couldn't read", font=big, fill=(255, 205, 120))
            d.text((x, 250), "nothing was filled in; type it from the frame", font=small, fill=(150, 150, 150))
        else:
            d.text((x, 66), "Slate read at the " + where, font=small, fill=(150, 190, 255))
        y = 112 if fill else 330
        if fill:
            for k in ("scene", "shot", "take"):
                v = fill.get(k)
                d.text((x, y), "%-6s" % k.capitalize(), font=big, fill=(170, 170, 170))
                d.text((x + 150, y), v["v"] if v else "-", font=big, fill=(255, 255, 255) if v else (110, 110, 110))
                if v:
                    ok = truth.get(k) in (None, "?") or truth.get(k) == v["v"]
                    d.text((x + 380, y + 18), "%d%% sure%s" % (round(v["conf"] * 100), "" if ok else "  WRONG"), font=small, fill=(120, 210, 140) if ok else (255, 110, 110))
                y += 66
            y += 10
        f = res["parsed"].get("fields", {})
        extra = ["%s %s" % (k, f[k]["v"]) for k in ("roll", "camera", "date", "prod", "director", "dop") if k in f]
        if extra:
            d.text((x, y), "Also on the board:", font=small, fill=(150, 150, 150))
            for i, t in enumerate(extra[:3]):
                d.text((x, y + 32 + 28 * i), t, font=small, fill=(220, 220, 220))
    t = "  ".join("%s %s" % (k, truth.get(k) if truth.get(k) is not None else "(none)") for k in ("scene", "shot", "take") if truth.get(k) != "?")
    d.text((24, H - 40), "on the board (hand-labelled): " + t, font=small, fill=(160, 160, 160))
    im.save(out)


if __name__ == "__main__":
    out, tag, mdir = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    man = json.load(open(os.path.join(mdir, "manifest.json")))
    for c in sys.argv[4:]:
        p = c if os.path.isabs(c) else os.path.join(mdir, c)
        o = os.path.join(out, os.path.splitext(os.path.basename(p))[0] + "-" + tag + ".png")
        card(p, o, tag, man.get(os.path.basename(p)) or {})
        print(o)
