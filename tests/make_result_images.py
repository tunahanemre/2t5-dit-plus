"""Sample result images for the slate reader: the slate frame the reader chose next to the values it read (Pillow). usage: make_result_images.py OUT_DIR [clip ...]
Default: a printed EN board, a handwritten TR board, an upside-down tail board, a digital slate and a real photographed board."""
from __future__ import annotations
import io, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image, ImageDraw
from dit import meta, slatereader as R
import slate_fixtures as F

FIX = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/slate-ocr"
DEFAULT = ["clips/en_marker.mp4", "clips/tr_hand.mp4", "clips/tail_upside_down.mp4", "clips/digital_tc.mp4", "real-clips/real_black_thursday.mp4"]


def card(path, out):
    res = R.read_clip(path, meta.probe(path))
    W, H = 1500, 560
    im = Image.new("RGB", (W, H), (24, 26, 30))
    d = ImageDraw.Draw(im)
    title, small, big = F.font("print", 30), F.font("print_light", 22), F.font("print", 46)
    d.text((24, 16), os.path.basename(path), font=title, fill=(235, 235, 235))
    if not res:
        d.text((24, 80), "no slate found: nothing written", font=big, fill=(200, 200, 200))
        im.save(out); return None
    fr = res["frame"]
    pic = Image.open(io.BytesIO(fr["jpeg"])).convert("RGB")
    if fr["upside_down"]:
        pic = pic.rotate(180)                                        # shown upright, as the clip's thumbnail is
    pic.thumbnail((900, 480))
    im.paste(pic, (24, 60))
    x = 960
    where = "%s of the clip, %.1f s%s" % ("end" if fr["region"] == "tail" else "start", fr["t"], ", board upside down" if fr["upside_down"] else "")
    d.text((x, 66), "Slate read at the " + where, font=small, fill=(150, 190, 255))
    y = 112
    f = res["parsed"]["fields"]
    for k in ("scene", "shot", "take"):
        v = f.get(k)
        d.text((x, y), "%-6s" % k.capitalize(), font=big, fill=(170, 170, 170))
        d.text((x + 150, y), v["v"] if v else "-", font=big, fill=(255, 255, 255) if v else (110, 110, 110))
        if v:
            d.text((x + 380, y + 18), "%d%% sure, from slate" % round(v["conf"] * 100), font=small, fill=(120, 210, 140))
        y += 66
    extra = ["%s %s" % (k, f[k]["v"]) for k in ("roll", "camera", "date", "prod", "director", "dop") if k in f]
    if f.get("tc"):
        extra.append("tc " + f["tc"]["v"])
    d.text((x, y + 10), "Also on the board:", font=small, fill=(150, 150, 150))
    for i, t in enumerate(extra[:6]):
        d.text((x, y + 44 + 30 * i), t, font=small, fill=(220, 220, 220))
    d.text((24, H - 36), "only EMPTY scene / shot / take are filled; a typed value is never changed", font=small, fill=(130, 130, 130))
    im.save(out)
    return res


if __name__ == "__main__":
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    for c in (sys.argv[2:] or DEFAULT):
        p = c if os.path.isabs(c) else os.path.join(FIX, c)
        card(p, os.path.join(out, os.path.splitext(os.path.basename(p))[0] + "-result.png"))
        print(os.path.join(out, os.path.splitext(os.path.basename(p))[0] + "-result.png"))
