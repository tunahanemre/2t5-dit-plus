"""Set up object detection on this Mac, from the app's own window (no Terminal, ever).  One background job with plain-word steps and a progress line:
  1. look for a model folder and a Python environment that are already here (the one-click start does this by itself);
  2. no Python environment: build one inside the app's own folder from the bundled, pinned package list (needs the internet once; Python 3.11 or newer must be installed);
  3. no model: the person presses "Download the model" (a separate download of about 7.3 GB from the model's public page; research and non-commercial licence: pressing the button is the consent);
  4. pin the model files (a one-time check), then hand over to the caller (the one-click start goes on).
Anything that needs the person stops with ONE plain line and a button that does the fix (`need`).  Nothing here touches media or a card.  Network and process calls are injectable (tests)."""
from __future__ import annotations
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request

from . import config, db, locate

log = logging.getLogger("dit.locate.setup")
MODEL_REPO = "nvidia/LocateAnything-3B"
HF = "https://huggingface.co"
REQ = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "locate", "requirements.txt")
PY_CANDIDATES = ("python3.12", "python3.11", "python3.13")
BREW_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
_lk = threading.Lock()
STATE = {"running": False, "step": "idle", "line": "", "pct": None, "need": None, "error": None, "done": False, "t0": None}
HOOKS = {"json": None, "file": None, "run": None}               # tests replace these


def status():
    with _lk:
        return dict(STATE)


def _set(**kw):
    with _lk:
        STATE.update(kw)


def app_dir(*a):
    return os.path.join(config.DATA, "object-finder", *a)


def find_system_python():
    for d in BREW_DIRS:
        for n in PY_CANDIDATES:
            p = os.path.join(d, n)
            if os.access(p, os.X_OK):
                return p
    return None


def _http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "2T5-DIT/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def _download(url, dest, on_bytes):
    """Resumable: bytes go to `dest.part` (a range request continues it), then the file is renamed into place."""
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    req = urllib.request.Request(url, headers={"User-Agent": "2T5-DIT/1.0", **({"Range": "bytes=%d-" % have} if have else {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        if have and r.status != 206:
            have = 0
        with open(part, "ab" if have else "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                on_bytes(len(b))
    os.rename(part, dest)


def _run_cmd(argv, on_line=None, timeout=3600):
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail = []
    for ln in p.stdout:
        tail = (tail + [ln.rstrip()])[-6:]
        if on_line:
            on_line(ln.rstrip())
    p.wait(timeout=timeout)
    return p.returncode, "\n".join(tail)


def build_python(on_line):
    """The Python environment, inside the app's own folder, from the bundled pinned list.  -> (python path, None) or (None, plain reason)."""
    sysp = find_system_python()
    if not sysp:
        return None, "Python 3.11 or newer is not installed on this Mac. Install it once from python.org (a normal installer), then press Fix it again"
    venv = app_dir("venv")
    os.makedirs(os.path.dirname(venv), exist_ok=True)
    run = HOOKS["run"] or _run_cmd
    rc, tail = run([sysp, "-m", "venv", venv])
    py = os.path.join(venv, "bin", "python")
    if rc != 0 or not os.path.isfile(py):
        return None, "The Python environment could not be created (%s)" % (tail.splitlines()[-1] if tail else "no detail")
    rc, tail = run([py, "-m", "pip", "install", "--no-input", "-r", REQ], on_line=on_line)
    if rc != 0:
        return None, "The packages could not be installed: %s. Check the internet connection and press Fix it again" % ((tail.splitlines() or ["no detail"])[-1][:160])
    return py, None


def download_model(on_pct):
    """The model's public files into the app's own folder.  -> (folder, None) or (None, plain reason)."""
    dest = app_dir("model")
    os.makedirs(dest, exist_ok=True)
    getj = HOOKS["json"] or _http_json
    getf = HOOKS["file"] or _download
    try:
        info = getj("%s/api/models/%s?blobs=true" % (HF, MODEL_REPO))
    except Exception as e:                                                  # noqa: BLE001
        return None, "The model's page could not be reached (%s). Check the internet connection and press Fix it again" % str(e)[:100]
    files = [s for s in info.get("siblings", []) if not s["rfilename"].startswith(".")]
    total = sum(int(s.get("size") or 0) for s in files) or 1
    got = [0]

    def on_bytes(n):
        got[0] += n
        on_pct(100.0 * got[0] / total, got[0], total)
    for s in files:
        out = os.path.join(dest, s["rfilename"])
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if os.path.isfile(out) and (not s.get("size") or os.path.getsize(out) == int(s["size"])):
            got[0] += os.path.getsize(out)
            continue
        try:
            getf("%s/%s/resolve/main/%s" % (HF, MODEL_REPO, s["rfilename"]), out, on_bytes)
        except Exception as e:                                              # noqa: BLE001
            return None, "The download stopped (%s). Press Fix it to carry on where it stopped" % str(e)[:100]
    return dest, None


NEED_MODEL = {"kind": "model", "line": "The object model is not on this Mac. It is a separate download of about 7.3 GB from the model's public page (research and non-commercial licence). Pressing Download is your agreement to that licence.",
              "button": "Download the model", "consent": True}


def _job(consent, then):
    try:
        _set(running=True, step="looking", line="Looking for the object model and its Python on this Mac...", pct=None, need=None, error=None, done=False, t0=time.time())
        locate.auto_setup()
        d = db.get_setting("locate_model_dir", "") or ""
        py = db.get_setting("locate_worker_python", "") or ""
        cmd = db.get_setting("locate_worker_cmd", []) or []
        if not (py or cmd):
            _set(step="python", line="Building the Python environment for the model (about 3 GB, once)...", pct=None)
            py, why = build_python(lambda ln: _set(line="Installing packages: " + ln[:90]))
            if not py:
                _set(running=False, step="needs you", need={"kind": "python", "line": why, "button": "Fix it", "consent": False}, line=why)
                return
            db.set_setting("locate_worker_python", py)
        if not d or not os.path.isdir(d):
            if not consent:
                _set(running=False, step="needs you", need=NEED_MODEL, line=NEED_MODEL["line"])
                return
            _set(step="download", line="Downloading the model...", pct=0.0)
            d, why = download_model(lambda p, g, t: _set(pct=round(p, 1), line="Downloading the model: %d%% (%.1f of %.1f GB)" % (p, g / 1e9, t / 1e9)))
            if not d:
                _set(running=False, step="needs you", need={"kind": "model", "line": why, "button": "Fix it", "consent": True}, line=why)
                return
            db.set_setting("locate_model_dir", d)
        okm, note, _i = locate.model_status(d)
        if not okm and note and "changed since" in note and not consent:   # never re-pin quietly: a changed folder may not be what was checked
            nd = {"kind": "changed", "line": "The files in the model folder changed since they were checked. If you changed them on purpose, press the button to check them again.", "button": "Check the files again", "consent": True}
            _set(running=False, step="needs you", need=nd, line=nd["line"])
            return
        _set(step="checking", line="Checking the model files (one time, about a minute)...", pct=None)
        locate.pin_model(d)
        _set(running=False, step="ready", line="Object detection is set up on this Mac.", done=True, need=None, pct=100.0)
        if then:
            then()
    except Exception as e:                                                  # noqa: BLE001
        log.exception("locate setup")
        _set(running=False, step="needs you", error=str(e)[:200], need={"kind": "error", "line": "Setting up stopped: %s. Press Fix it to try again" % str(e)[:140], "button": "Fix it", "consent": False})


def start(consent=False, then=None):
    """Begin (or continue) the set-up in the background.  Idempotent while one runs."""
    with _lk:
        if STATE["running"]:
            return dict(STATE)
        STATE.update(running=True, step="looking", line="Starting...", need=None, error=None, done=False)
    threading.Thread(target=_job, args=(consent, then), daemon=True, name="locate-setup").start()
    return status()


def reset():
    _set(running=False, step="idle", line="", pct=None, need=None, error=None, done=False, t0=None)
