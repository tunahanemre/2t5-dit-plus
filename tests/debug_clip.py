"""Show what the reader saw in one clip: every reading's fields per frame / look / method, and the final decision. python debug_clip.py <clip> (env DIT_CODE, DIT_SLATE_OCR)"""
import os, sys
CODE = os.environ.get("DIT_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
from dit import meta, slatereader

p = sys.argv[1]
dbg = {}
res = slatereader.read_clip(p, meta.probe(p), debug=dbg)
run = dbg["run"]
print("plain reads:", len(run.reads), "seen:", len(run.seen), "hints:", len(run.hints), "board readings:", len(run.board))
for c in run.reads[:4]:
    print("  plain t=%s ud=%s %s" % (c["t"], c["upside_down"], {k: v["v"] for k, v in c["parsed"]["fields"].items()}))
for b in run.board:
    pp = b["parsed"]
    print("  board t=%s %-5s %-8s %-7s rot=%s fam=%s slate=%s %s" % (b["t"], b["kind"], b["method"], b["look"], b["rot"], pp["labels"], pp["is_slate"], {k: v["v"] for k, v in pp["fields"].items()}))
    if "-v" in sys.argv:
        print("      words:", " / ".join(o["t"] for o in b.get("obs", []))[:400])
fill, maybe = slatereader.decide(run)
print("FILL", {k: (v["v"], v["conf"], v["votes"]) for k, v in fill.items()})
print("MAYBE", maybe)
