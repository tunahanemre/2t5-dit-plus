"""A stand-in for the object finder's model worker (same protocol as dit/locate_worker.py, no torch).  Runs as `python locate_stub_worker.py [--model X ...]`.
Behavior comes from the control file named by STUB_CTL (re-read for every request): {"fail": true -> reply ok:false, "die": true -> exit without answering, "delay": seconds, "all": true -> every
label of the prompt is found (default: only the first)}; STUB_LOG gets one line per request (prompt + image).  It takes the same model lock as the real worker, so two loaders never run together."""
import fcntl
import json
import os
import sys
import time

LOCK = os.environ.get("LOCATE_MODEL_LOCK") or os.path.join(os.path.expanduser("~"), ".2t5-locate-model.lock")
fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o644)
ok = False
for _ in range(4):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ok = True
        break
    except OSError:
        time.sleep(0.1)
if not ok:
    sys.stdout.write('@@{"error": "model busy"}\n')
    sys.stdout.flush()
    sys.exit(3)
os.write(fd, ("%d\n" % os.getpid()).encode())


def say(o):
    sys.stdout.write("@@" + json.dumps(o) + "\n")
    sys.stdout.flush()


def ctl():
    try:
        return json.load(open(os.environ["STUB_CTL"]))
    except (KeyError, OSError, ValueError):
        return {}


say({"ready": True, "device": "stub", "load_s": 0.0})
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    c = ctl()
    if c.get("delay"):
        time.sleep(float(c["delay"]))
    if os.environ.get("STUB_LOG"):
        with open(os.environ["STUB_LOG"], "a") as f:
            f.write(json.dumps({"prompt": req["prompt"], "image": os.path.basename(req["image"]), "t": time.time(), "pid": os.getpid()}) + "\n")
    if c.get("die"):
        os._exit(1)
    if c.get("fail"):
        say({"id": req["id"], "ok": False, "error": "stub failure"})
        continue
    labels = [x.replace("</c>", "").strip() for x in req["prompt"].split("</c>") if x.strip()]
    use = labels if c.get("all") else labels[:1]
    dets = [{"label": l, "box_norm1000": [100 + 10 * i, 100, 500 + 10 * i, 600]} for i, l in enumerate(use)]
    say({"id": req["id"], "ok": True, "size": [320, 180], "seconds": 0.01, "answer": "stub", "detections": dets})
