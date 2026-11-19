"""Runs the shared STD-phone checker (phone_check.py) against /m of a private server with no drives. Not collected by pytest.
Usage: PHONE_CHECK_PY=<path to phone_check.py> DIT_VENV_PY=<venv python> python3 tests/run_phone_check.py OUT_DIR"""
import json, os, subprocess, sys, tempfile, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import quiet_first_run, SANDBOX, wait_for
PORT = 2571
OUT = sys.argv[1]
root = tempfile.mkdtemp(prefix="ui-mpc-", dir=SANDBOX); os.makedirs(os.path.join(root, "vols"))
env = dict(os.environ, DIT_NO_GUI_OPEN="1", DIT_DRIVE_ASK="0", DIT_STATE_DIR=os.path.join(root, "state"), DIT_ROLE="node", DIT_SLOT="0", DIT_NODE_RECOVERING="0", DIT_BIND_TAILNET="0",
           DIT_DATA=os.path.join(root, "data"), DIT_VOLUMES=os.path.join(root, "vols"), DIT_PORT=str(PORT), DIT_TELEGRAM_ENV=os.path.join(root, "none.env"))
quiet_first_run(env["DIT_STATE_DIR"])
srv = subprocess.Popen([os.environ["DIT_VENV_PY"], os.path.join(os.path.dirname(__file__), "..", "server.py")], env=env, stdout=open(os.path.join(root, "srv.log"), "w"), stderr=subprocess.STDOUT)
try:
    wait_for(lambda: srv.poll() is None and json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT).read()).get("ok"), 40)
    r = subprocess.run([sys.executable, os.environ["PHONE_CHECK_PY"], "http://127.0.0.1:%d/m/" % PORT, "--views", "#live,#clips,#reports,#more", "--theme", "both", "--theme-key", "dit-theme", "--standalone-inset", "59", "--out", OUT], capture_output=True, text=True)
    print(r.stdout[-6000:]); print(r.stderr[-1500:]); print("exit", r.returncode)
finally:
    srv.terminate()
