"""Re-run only the VOTE on saved readings (eval_slate_v2.py results json) with other thresholds, in seconds: python redecide.py <results.json> <manifest dir> [MIN_FRAMES MIN_SHARE CONF_MIN]"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dit import slatereader as R

res = json.load(open(sys.argv[1]))
mans = {}
for d in sys.argv[2].split(","):
    mans.update(json.load(open(os.path.join(d, "manifest.json"))))
if len(sys.argv) > 3:
    R.MIN_FRAMES, R.MIN_SHARE, R.CONF_MIN = int(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5])


class Run:
    pass


def mk(c):
    return {"t": c["t"], "region": c["region"], "upside_down": c["upside_down"], "variant": c.get("variant"), "look": c.get("look"), "method": c.get("method"), "rot": c.get("rot"),
            "quad": c.get("quad"), "jpeg": b"", "parsed": dict(c["p"], text="", score=c["p"].get("score", 0))}


tot = {"ok": 0, "miss": 0, "wrong": 0, "pos": 0, "syn_ok": 0, "syn_pos": 0}
wrongs = []
for r in res["rows"]:
    rd = r.get("readings")
    if rd is None:
        continue
    run = Run()
    run.reads, run.board, run.seen, run.hints, run.claps, run.frames = [mk(c) for c in rd["reads"]], [mk(c) for c in rd["board"]], [], [], {}, {}
    fill, _ = R.decide(run)
    got = {k: v["v"] for k, v in fill.items()}
    truth = mans.get(r["clip"]) or {"scene": None, "shot": None, "take": None}
    syn = r["dir"] == "clips"
    for f in ("scene", "shot", "take"):
        tv, gv = truth.get(f), got.get(f)
        if tv == "?":
            continue
        if tv is None:
            if gv is not None:
                tot["wrong"] += 1
                wrongs.append((r["clip"], f, gv, "none on board"))
            continue
        tot["syn_pos" if syn else "pos"] += 1
        if gv == tv:
            tot["syn_ok" if syn else "ok"] += 1
        elif gv is None:
            tot["miss"] += 1
        else:
            tot["wrong"] += 1
            wrongs.append((r["clip"], f, gv, tv))
print(tot)
for w in wrongs:
    print("  WRONG", w)
