"""Draw what the board side sees in a clip's frame: python debug_board.py <clip> <t> <out_prefix>   (env DIT_CODE, DIT_SLATE_OCR)
Saves <out_prefix>-board.jpg (straightened board / crop with the grid or virtual cells drawn and numbered) and prints the cells."""
import io, os, subprocess, sys
CODE = os.environ.get("DIT_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
from PIL import Image, ImageDraw
from dit import slateboard as B, slatereader as R, slateparse as P

clip, t, outp = sys.argv[1], sys.argv[2], sys.argv[3]
jb = subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-ss", t, "-i", clip, "-frames:v", "1", "-vf", "scale='min(3840,iw)':-2", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "2", "pipe:1"], capture_output=True).stdout
img = Image.open(io.BytesIO(jb)).convert("RGB")
W, H = img.size
quads = B.pick_quads(R.rects(jb), W, H)
print("quads", len(quads))
if quads:
    board, kind = B.straighten(img, quads[0]), "quad"
else:
    obs = R.ocr([jb], "up", 0.012)[0]
    roi = B.roi_from_obs(obs)
    board, kind = (B.crop_roi(img, roi), "roi") if roi else (img, "frame")
dark = B.polarity(board)
lk = B.looks(board, dark)
print(kind, board.size, "dark", dark, [n for n, _ in lk])
cells = B.grid_cells(lk[0][1])
src = "grid"
if not cells:
    obs = R.ocr([B.jpeg(lk[0][1])], "up", 0.012)[0]
    cells, src = B.virtual_cells(obs, lk[0][1].size), "virtual"
print(src, len(cells))
dr = board.copy()
d = ImageDraw.Draw(dr)
for i, c in enumerate(cells):
    d.rectangle(c, outline=(255, 0, 0), width=5)
    d.text((c[0] + 8, c[1] + 8), str(i), fill=(255, 0, 0))
    print(i, c)
dr.thumbnail((1800, 1800))
dr.save(outp + "-board.jpg", quality=88)
