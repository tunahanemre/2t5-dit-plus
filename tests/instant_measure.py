"""MEASURE: click -> paint of the main actions, on a loaded machine (CPU 4x, +60 ms per request) and on an idle one, plus the idle churn of the page (mutations, requests,
long tasks per 6 s). Prints a table and writes JSON (argv[1]). argv[2] = comma list of groups (default all): tab,project,settings,fake,clips.
usage: DIT_VENDOR_FFMPEG=<folder with ffmpeg> ~/.pyenv/versions/3.10.12/bin/python3 -u -I tests/instant_measure.py OUT.json [groups]"""
import json, os, sys, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from instant_lib import Env, browsers_running
from instant_scen import run_all, table

GROUPS = {"tab": ["tab"], "project": ["project"], "settings": ["settings"], "fake": ["fake"], "clips": ["clips"]}
out = sys.argv[1] if len(sys.argv) > 1 else "instant_measure.json"
groups = sys.argv[2].split(",") if len(sys.argv) > 2 else list(GROUPS)
env = Env()
try:
    result = {}
    for label, on in (("loaded", True), ("idle", False)):
        env.load(on)
        result[label] = {}
        for g in groups:
            try:
                part = run_all(env, GROUPS[g])
                result[label].update(part)
                print("[%s] %s" % (label, g)); print(table(part), flush=True)
            except Exception:
                print("[%s] group %s FAILED" % (label, g)); traceback.print_exc()
                try:
                    env.pg.reload(); env.settle(2500); env.hook_views()
                except Exception:
                    pass
    env.load(True)
    try:
        env.go("offload"); env.settle(1500)
        result["churn_offload"] = env.idle(6000)
        env.go("library"); env.settle(1500)
        result["churn_clips"] = env.idle(6000)
        print("\nchurn offload", json.dumps(result["churn_offload"]))
        print("churn clips  ", json.dumps(result["churn_clips"]))
    except Exception:
        traceback.print_exc()
    result["errors"] = env.pg.errs[:10]
    print("page errors", result["errors"])
    result["browsers"] = browsers_running(os.getpid())
    print("headless chromium instances (descendants of this test):", result["browsers"])
    json.dump(result, open(out, "w"), indent=1, default=str)
finally:
    env.close()
