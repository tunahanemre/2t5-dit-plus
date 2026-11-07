"""Measure the slate reader on a folder of clips with a manifest.json (ground truth): detection rate, field accuracy, false fills, time per clip.
python eval_slate_reader.py [clips dir] [--save <dir>]   (--save writes the slate frame of each hit as <name>-slate.jpg)"""
from __future__ import annotations
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dit import meta, slatereader

DIR = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/slate-ocr/clips"


def run(d=DIR, save=None, quiet=False):
    man = json.load(open(os.path.join(d, "manifest.json")))
    rows, tot = [], {"pos": 0, "hit": 0, "core": 0, "core_ok": 0, "other": 0, "other_ok": 0, "neg": 0, "false": 0, "wrong": 0}
    for name, truth in sorted(man.items()):
        p = os.path.join(d, name)
        tech = meta.probe(p)
        t0 = time.time()
        res = slatereader.read_clip(p, tech)
        sec = round(time.time() - t0, 1)
        got = {k: v["v"] for k, v in res["parsed"]["fields"].items()} if res else {}
        if truth is None:
            tot["neg"] += 1
            tot["false"] += 1 if res else 0
            rows.append((name, "NO SLATE", "FALSE HIT %s" % got if res else "ok (nothing)", sec))
            continue
        tot["pos"] += 1
        tot["hit"] += 1 if res else 0
        bad = []
        for f in ("scene", "shot", "take"):
            if truth.get(f) is None:                                    # not on the board: reading something would be a false fill
                if got.get(f) is not None:
                    tot["wrong"] += 1
                    bad.append("%s %s but the board has none" % (f, got.get(f)))
                continue
            tot["core"] += 1
            if got.get(f) == truth[f]:
                tot["core_ok"] += 1
            else:
                bad.append("%s %s!=%s" % (f, got.get(f), truth[f]))
                if got.get(f) is not None:
                    tot["wrong"] += 1
        for f in ("roll", "camera", "date"):
            if truth.get(f) is not None:
                tot["other"] += 1
                tot["other_ok"] += 1 if got.get(f) == truth[f] else 0
        where = "%s@%ss%s" % (res["frame"]["region"], res["frame"]["t"], " upside-down" if res["frame"]["upside_down"] else "") if res else "-"
        if res and save:
            os.makedirs(save, exist_ok=True)
            open(os.path.join(save, os.path.splitext(name)[0] + "-slate.jpg"), "wb").write(res["frame"]["jpeg"])
        rows.append((name, "hit " + where if res else "MISSED", "all core ok" if not bad else "; ".join(bad), sec))
    if not quiet:
        for r in rows:
            print("%-26s %-34s %-52s %5.1fs" % r)
        print(json.dumps(tot))
    return rows, tot


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    sv = sys.argv[sys.argv.index("--save") + 1] if "--save" in sys.argv else None
    if sv and sv in a:
        a.remove(sv)
    run(a[0] if a else DIR, sv)
