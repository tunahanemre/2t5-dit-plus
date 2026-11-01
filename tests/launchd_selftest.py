"""On-machine check of the LAUNCHD-run server against disk images in the real /Volumes (what a permission prompt or a launchd
environment problem would break). Run on the MacBook with the live job stopped; leaves nothing behind. Not collected by pytest."""
import json, os, plistlib, subprocess, sys, time, tempfile, shutil, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import Imgs, fill_sony_card, wait_for, sh
HOME = os.path.expanduser("~"); UID = os.getuid()
ROOT = os.path.join(HOME, ".2t5-dit", "_selftest", "launchd"); os.makedirs(ROOT, exist_ok=True)
LABEL = "com.2t5.dit-server-selftest"; PORT = 2568; PLIST = os.path.join(ROOT, LABEL + ".plist")
imgs = Imgs(os.path.join(ROOT, "img"))
def call(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())
def attach_real(name):                       # into the real /Volumes, hidden from Finder
    r = sh("hdiutil", "attach", "-nobrowse", "-plist", os.path.join(imgs.root, name + ".dmg"))
    ent = [e for e in plistlib.loads(r.stdout.encode())["system-entities"] if e.get("mount-point")][0]
    imgs.attached[name] = (ent["dev-entry"], ent["mount-point"]); return ent["mount-point"]
out = {"ok": False}
try:
    plistlib.dump({"Label": LABEL, "ProgramArguments": [HOME + "/.2t5-dit/venv/bin/python", HOME + "/.2t5-dit/app/server.py"],
                   "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin", "DIT_PORT": str(PORT), "DIT_ROLE": "primary", "DIT_STATE_DIR": ROOT + "/state", "DIT_BIND_TAILNET": "0", "DIT_DATA": ROOT + "/data", "DIT_TELEGRAM_ENV": ROOT + "/none.env"},
                   "RunAtLoad": True, "KeepAlive": False, "StandardErrorPath": ROOT + "/err.log", "StandardOutPath": ROOT + "/out.log", "ProcessType": "Interactive"}, open(PLIST, "wb"))
    sh("launchctl", "bootstrap", "gui/%d" % UID, PLIST)
    wait_for(lambda: call("GET", "/health"), 20, what="selftest server under launchd")
    out["health"] = call("GET", "/health")
    pid = call("POST", "/project", {"name": "2026-11-ZZZSELF-TEST", "client": "ZZZ"})["id"]
    call("POST", "/camera", {"project_id": pid, "label": "Cam A", "brand": "Sony", "model": "ILME-FX6", "body_serial": "4201234", "operator": "Test"})
    for n, role in (("DITSELF_A", "A"), ("DITSELF_B", "B")):
        imgs.make(n, 96, "Journaled HFS+"); mp = attach_real(n)
        wait_for(lambda: [c for c in call("GET", "/state")["cards"] if c["name"] == n], 25, what="drive seen in the real /Volumes")
        call("POST", "/drive/prepare", {"mount": mp}); time.sleep(1.5)
        did = [c for c in call("GET", "/state")["cards"] if c["name"] == n][0]["drive_id"]; call("POST", "/drive/assign", {"drive_id": did, "project_id": pid, "role": role})
    imgs.make("DITSELF_CRD", 64, "ExFAT"); imgs.prefill("DITSELF_CRD", lambda mp: fill_sony_card(mp, "4201234", 3, 300))
    t0 = time.time(); attach_real("DITSELF_CRD")
    c = wait_for(lambda: [c for c in call("GET", "/state")["cards"] if c.get("state") in ("done", "failed", "one_copy", "attention", "blocked")], 120, what="job end")[0]
    out["seconds_from_plug_to_done"] = round(time.time() - t0, 1)
    out["state"] = c["state"]; out["label"] = c["label"]; out["copies"] = [(d["role"], d["state"], d["mhl_ok"]) for d in c["copies"]]
    out["read_only_card"] = c.get("read_only")
    out["ok"] = c["state"] == "done"
finally:
    out["err_log_tail"] = open(ROOT + "/err.log").read()[-600:] if os.path.exists(ROOT + "/err.log") else ""
    subprocess.run(["launchctl", "bootout", "gui/%d/%s" % (UID, LABEL)], capture_output=True)
    for n in list(imgs.attached): imgs.detach(n)
    print(json.dumps(out, indent=1))
