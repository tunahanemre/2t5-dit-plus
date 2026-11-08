"""Slate reader v2 evaluation: per-field accuracy and WRONG FILLS on folders of clips with a manifest.json (truth per clip: scene/shot/take).
Truth value: a string = what is on the board; null = the board has nothing there (any fill is a wrong fill); "?" = on the board but not readable by eye (not scored, not a wrong fill).
A clip with no slate at all is {"scene": null, "shot": null, "take": null} or the whole entry null.

python eval_slate_v2.py <label> <out.json> <dir> [<dir> ...]     env DIT_CODE=<repo root to measure> (default: this repo)
Per field: ok (right value written), miss (nothing written, truth present), wrong (a value written that is not the truth, or written where the board has none)."""
from __future__ import annotations
import json, os, sys, time

CODE = os.environ.get("DIT_CODE") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
from dit import meta, slatereader  # noqa: E402

FIELDS = ("scene", "shot", "take")


def fills(res):
    """The values the reader would WRITE into the clip: v2 returns them in res['fill']; the old code writes every parsed core field."""
    if not res:
        return {}
    if "fill" in res:
        return {k: v["v"] for k, v in res["fill"].items()}
    return {k: v["v"] for k, v in res["parsed"]["fields"].items() if k in FIELDS}


def run(label, out, dirs):
    rows, tot = [], {"clips": 0, "pos_fields": 0, "ok": 0, "miss": 0, "wrong": 0, "null_fields": 0, "null_clean": 0, "found": 0, "unread": 0, "ms": 0}
    for d in dirs:
        man = json.load(open(os.path.join(d, "manifest.json")))
        for name, truth in sorted(man.items()):
            p = os.path.join(d, name)
            if not os.path.isfile(p):
                continue
            tech = meta.probe(p)
            t0 = time.time()
            dbg = {}
            res = slatereader.read_clip(p, tech, debug=dbg)
            ms = int((time.time() - t0) * 1000)
            run = dbg.get("run")
            slim = lambda c, extra=(): {"t": c["t"], "region": c.get("region", "head"), "upside_down": c.get("upside_down", False), "variant": c.get("variant"), "look": c.get("look"), "method": c.get("method"),
                                        "rot": c.get("rot"), "quad": c.get("quad"), "p": {k: c["parsed"][k] for k in ("fields", "is_slate", "families", "labels", "score")}}
            saved = {"reads": [slim(c) for c in run.reads], "board": [slim(b) for b in run.board]} if run else None
            got = fills(res)
            truth = truth or {"scene": None, "shot": None, "take": None}
            tot["clips"] += 1
            tot["ms"] += ms
            tot["found"] += 1 if res else 0
            tot["unread"] += 1 if (res and not got) else 0
            fr = {}
            for f in FIELDS:
                tv, gv = truth.get(f), got.get(f)
                if tv == "?":
                    fr[f] = "skip"
                elif tv is None:
                    tot["null_fields"] += 1
                    if gv is None:
                        tot["null_clean"] += 1
                        fr[f] = "clean"
                    else:
                        tot["wrong"] += 1
                        fr[f] = "WRONG %s (board has none)" % gv
                else:
                    tot["pos_fields"] += 1
                    if gv == tv:
                        tot["ok"] += 1
                        fr[f] = "ok"
                    elif gv is None:
                        tot["miss"] += 1
                        fr[f] = "miss"
                    else:
                        tot["wrong"] += 1
                        fr[f] = "WRONG %s != %s" % (gv, tv)
            rows.append({"dir": os.path.basename(d.rstrip("/")), "clip": name, "truth": truth, "got": got, "res": fr, "found": bool(res), "ms": ms,
                         "t": res["frame"]["t"] if res else None, "stats": (res or {}).get("stats"), "readings": saved})
            print("%-34s %-8s %-9s %-9s %-9s %5.1fs" % (name[:34], "found" if res else "-", fr["scene"][:9], fr["shot"][:9], fr["take"][:9], ms / 1000.0), flush=True)
    tot["acc"] = round(tot["ok"] / tot["pos_fields"], 3) if tot["pos_fields"] else None
    print(label, json.dumps(tot))
    json.dump({"label": label, "totals": tot, "rows": rows}, open(out, "w"), indent=1)


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], sys.argv[3:])
