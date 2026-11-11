"""Before/after height of the running offload panel (fix/users-go-tiles-speed). Usage: python3 tests/panel_height_measure.py <source tree> [port]
Starts a real server from <source tree> on private data, feeds the same synthetic live frame, prints the panel height at 1280 and 390 px (expanded, and collapsed when the tree has the chevron). One headless Chromium."""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
tree = os.path.abspath(sys.argv[1]); PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 2597
root = tempfile.mkdtemp(prefix="phm-", dir=SANDBOX)
env = dict(os.environ, DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0", DIT_DATA=os.path.join(root, "data"), DIT_PORT=str(PORT), DIT_RESERVE_GB="0", DIT_VOLUMES=os.path.join(root, "none"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ.get("DIT_VENV_PY", sys.executable), os.path.join(tree, "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
series = [20 + (i % 7) for i in range(60)]
disks = [{"id": "src:read", "role": "src", "label": "Card Untitled", "dir": "read", "bus": "USB", "fs": "ExFAT", "name": "Untitled", "now": 47.5, "avg": 46.1, "peak": 52.0, "series": series, "history_avg": None, "history_runs": 0, "slow": False},
         {"id": "A:write", "role": "A", "label": "Copy A STUDIO-ARCHIVE-A", "dir": "write", "bus": "USB", "fs": "Journaled HFS+", "name": "STUDIO-ARCHIVE-A", "now": 44.0, "avg": 45.0, "peak": 61.0, "series": series, "history_avg": 45.4, "history_runs": 5, "slow": False},
         {"id": "A:read", "role": "A", "label": "Copy A read-back", "dir": "read", "bus": "USB", "fs": "Journaled HFS+", "name": "STUDIO-ARCHIVE-A", "now": 127.0, "avg": 120.0, "peak": 140.0, "series": series, "history_avg": None, "history_runs": 0, "slow": False}]
ph = [{"key": k, "state": s, "frac": f, "mbs": 47.5 if s == "active" else None, "eta": 157 if s == "active" else None, "elapsed": 90} for k, s, f in
      (("copy", "done", 1), ("verify", "active", .5), ("mhl", "pending", 0), ("metadata", "pending", 0), ("thumbs", "pending", 0), ("reports", "pending", 0))]
job = {"job_id": 1, "card": "Untitled COPY", "phase": "verify", "paused": False, "overall": .5, "bytes": {"done": 5.1e9, "total": 10.2e9}, "mbs_now": 47.5, "mbs_avg": 37.1, "eta": 157, "elapsed": 162, "files": {"done": 0, "total": 23},
       "file": {"name": "DCIM/100GOPRO/GH018954.MP4", "idx": 1, "of": 23, "size": 4e8, "done": 1e8}, "vfile": {}, "dests": [{"role": "A", "name": "STUDIO-ARCHIVE-A", "written": 10.2e9, "of": 10.2e9, "verified_bytes": 5e9, "verify_files": 3, "free_after": 2.5e12}],
       "disks": disks, "bottleneck": {"text": "reader 47 MB/s, limited by Copy A read-back 127 MB/s", "limiter": "Copy A read-back", "mbs": 127.0, "reader_mbs": 47.0}, "data": {"gb_per_min": 2.2, "clip_bitrate_mbps": 100}, "phases": ph, "state": "running", "verdict": None}
out = {}
try:
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=5).read().decode()).get("ok"), 40, what="server")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        for w in (1280, 390):
            ctx = b.new_context(viewport={"width": w, "height": 900}); ctx.add_init_script("try{sessionStorage.setItem('dit-ready-seen','1');localStorage.setItem('dit-sse','0')}catch(e){}")
            pg = ctx.new_page(); pg.goto("http://127.0.0.1:%d/" % PORT); pg.wait_for_selector(".tab"); time.sleep(0.8)
            pg.evaluate("document.querySelector('.tab[data-v=offload]').click()"); time.sleep(0.6)
            pg.evaluate("(d) => window.__live.feed(d)", {"jobs": [job], "queue": [], "finished": [], "needs": [], "peer": None}); time.sleep(0.4)
            if pg.evaluate("!!document.querySelector('.lv.is-col')"): pg.click("[data-lv-toggle]"); time.sleep(0.4)
            out["%d expanded" % w] = pg.evaluate("Math.round(document.querySelector('.lv').getBoundingClientRect().height)")
            if pg.query_selector("[data-lv-toggle]"):
                pg.click("[data-lv-toggle]"); time.sleep(0.4); out["%d collapsed" % w] = pg.evaluate("Math.round(document.querySelector('.lv').getBoundingClientRect().height)")
            ctx.close()
        b.close()
finally:
    srv.terminate(); time.sleep(1); print(json.dumps(out))
