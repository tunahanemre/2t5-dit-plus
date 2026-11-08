"""Draw the board quads dit finds on each clip's middle frame, as one contact sheet: python debug_quads.py <out.jpg> <clip> [<clip> ...]  (env DIT_CODE, DIT_SLATE_OCR)"""
import io, os, subprocess, sys
CODE = os.environ.get("DIT_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
from PIL import Image, ImageDraw
from dit import slateboard, slatereader

out, clips = sys.argv[1], sys.argv[2:]
tiles = []
for c in clips:
    jb = subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-ss", "0.6", "-i", c, "-frames:v", "1", "-vf", "scale=1280:-2", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"], capture_output=True).stdout
    img = Image.open(io.BytesIO(jb)).convert("RGB")
    W, H = img.size
    q = slateboard.pick_quads(slatereader.rects(jb), W, H, 3)
    d = ImageDraw.Draw(img)
    for k, qq in enumerate(q):
        d.line([tuple(p) for p in qq] + [tuple(qq[0])], fill=(255, 0, 0) if k == 0 else (0, 200, 255), width=6)
    d.text((10, 10), "%s quads=%d" % (os.path.basename(c)[:30], len(q)), fill=(255, 255, 0))
    img.thumbnail((480, 360))
    tiles.append(img)
cols = 4
rows = (len(tiles) + cols - 1) // cols
sh = Image.new("RGB", (cols * 480, rows * 360), (20, 20, 20))
for i, t in enumerate(tiles):
    sh.paste(t, ((i % cols) * 480, (i // cols) * 360))
sh.save(out, quality=85)
