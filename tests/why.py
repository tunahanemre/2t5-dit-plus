"""Who voted for what: python why.py <results.json> <clip> <field>"""
import json, sys
res = json.load(open(sys.argv[1]))
for r in res["rows"]:
    if r["clip"].startswith(sys.argv[2]):
        rd = r["readings"]
        for src in ("reads", "board"):
            for c in rd[src]:
                v = c["p"]["fields"].get(sys.argv[3])
                if v:
                    print(src, c["t"], c.get("method"), c.get("look"), c.get("variant"), v["v"], v["how"], "slate" if c["p"]["is_slate"] else "-")
