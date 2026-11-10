"""Set up object detection on this Mac, from the app's own window (no Terminal, ever).  One background job with plain-word steps and a progress line:
  1. look for a model folder and a Python environment that are already here (the one-click start does this by itself);
  2. no Python environment: build one inside the app's own folder from the bundled, pinned package list (needs the internet once; Python 3.11 or newer must be installed);
  3. no model: the person presses "Download the model" (a separate download of about 7.3 GB from the model's public page; research and non-commercial license: pressing the button is the consent);
  4. pin the model files (a one-time check), then hand over to the caller (the one-click start goes on).
Anything that needs the person stops with ONE plain line and a button that does the fix (`need`).  Nothing here touches media or a card.  Network and process calls are injectable (tests)."""
from __future__ import annotations
import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

from . import config, db, locate

log = logging.getLogger("dit.locate.setup")
MODEL_REPO = "nvidia/LocateAnything-3B"
MODEL_REV = "c32291ca5e996f5a7a485845b4f57a233936bba0"
PINNED_SHAS = {
    "model-00001-of-00002.safetensors": "923cfc10fed19808067da6df85a9a4220ddc1f9eb91ceee94c0fecd05d0f2d58",
    "model-00002-of-00002.safetensors": "3459ba101f40594f3f62d3312014f1f8378b4ba3da3b1d562480045938fc7d47",
}
HF = "https://huggingface.co"
REQ = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "locate", "requirements.txt")
PY_CANDIDATES = ("python3.11", "python3.12", "python3.13")
BREW_DIRS = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/Library/Frameworks/Python.framework/Versions/3.11/bin",
    "/Library/Frameworks/Python.framework/Versions/3.12/bin",
    "/Library/Frameworks/Python.framework/Versions/3.13/bin",
)
_lk = threading.Lock()
STATE = {"running": False, "step": "idle", "line": "", "pct": None, "need": None, "error": None, "done": False, "t0": None}
_PENDING = {"consent": False, "then": []}
HOOKS = {"json": None, "file": None, "run": None}               # tests replace these


def status():
    with _lk:
        return dict(STATE)


def _set(**kw):
    with _lk:
        STATE.update(kw)


def app_dir(*a):
    return os.path.join(config.DATA, "object-finder", *a)


def python_ready(py):
    if not (py and os.path.isfile(py) and os.access(py, os.X_OK)):
        return False
    try:
        if os.path.realpath(py) == os.path.realpath(app_dir("venv", "bin", "python")):
            return os.path.isfile(app_dir("venv", ".ready"))
    except OSError:
        return False
    return True


def find_system_python():
    for d in BREW_DIRS:
        for n in PY_CANDIDATES:
            p = os.path.join(d, n)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def _http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "2T5-DIT/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(4 << 20), b""):
            h.update(b)
    return h.hexdigest().lower()


def _download(url, dest, on_bytes, expected_size=None, expected_sha=None):
    """Resumable: bytes go to `dest.part` (a range request continues it), checked against size and sha256 when known, then renamed into place."""
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if expected_size and have > int(expected_size):
        have = 0
    if expected_size and have == int(expected_size):
        on_bytes(have)
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "2T5-DIT/1.0", **({"Range": "bytes=%d-" % have} if have else {})})
        with urllib.request.urlopen(req, timeout=60) as r:
            if have and r.status == 206:
                on_bytes(have)
            else:
                have = 0
            with open(part, "ab" if have else "wb") as f:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    on_bytes(len(b))
    if expected_size and os.path.getsize(part) != int(expected_size):
        raise ValueError("incomplete file (%d of %d bytes)" % (os.path.getsize(part), int(expected_size)))
    if expected_sha and _sha256_file(part) != expected_sha.lower():
        open(part, "wb").close()
        raise ValueError("checksum mismatch for %s" % os.path.basename(dest))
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

    def _safe_line(ln):
        low = (ln or "").lower()
        if not on_line or "pip " in low or "[notice]" in low:
            return
        on_line(ln)

    rc, tail = run([py, "-m", "pip", "install", "--no-input", "--isolated", "--disable-pip-version-check", "--prefer-binary", "-r", REQ], on_line=_safe_line)
    if rc != 0:
        clean_tail = [ln for ln in (tail or "").splitlines() if "pip " not in ln.lower() and "[notice]" not in ln.lower()]
        return None, "The packages could not be installed: %s. Check the internet connection and press Fix it again" % ((clean_tail or ["connection error"])[-1][:160])
    rc2, tail2 = run([py, "-I", "-c", "import torch, transformers, PIL, peft, einops"])
    if rc2 != 0:
        return None, "The packages did not finish installing (%s). Press Fix it again" % (((tail2 or "").splitlines() or ["missing module"])[-1][:140])
    os.makedirs(venv, exist_ok=True)
    with open(app_dir("venv", ".ready"), "w", encoding="utf-8") as rf:
        rf.write("ok\n")
    return py, None


def download_model(on_pct):
    """The model's public files into the app's own folder.  -> (folder, None) or (None, plain reason)."""
    dest = app_dir("model")
    os.makedirs(dest, exist_ok=True)
    dest_real = os.path.realpath(dest)
    getj = HOOKS["json"] or _http_json
    getf = HOOKS["file"]
    try:
        info = getj("%s/api/models/%s/revision/%s?blobs=true" % (HF, MODEL_REPO, MODEL_REV))
    except Exception as e:                                                  # noqa: BLE001
        return None, "The model's page could not be reached (%s). Check the internet connection and press Fix it again" % str(e)[:100]
    files = []
    for s in info.get("siblings", []):
        rel_name = str(s.get("rfilename") or "")
        if not rel_name:
            continue
        if os.path.isabs(rel_name) or ".." in rel_name.replace("\\", "/").split("/"):
            return None, "The model's file list contained an unsafe path"
        if rel_name.startswith("."):
            continue
        out = os.path.join(dest, rel_name)
        if not os.path.realpath(out).startswith(dest_real + os.sep):
            return None, "The model's file list contained an unsafe path"
        files.append((rel_name, out, s))
    if getf is None and not (set(PINNED_SHAS) <= {rn for rn, _o, _s in files}):
        return None, "The model's file list was incomplete. Press Fix it to try again"
    total = sum(int(s.get("size") or 0) for _rn, _o, s in files) or 1
    got = [0]

    def on_bytes(n):
        got[0] += n
        on_pct(min(100.0, 100.0 * got[0] / total), got[0], total)

    for rel_name, out, s in files:
        os.makedirs(os.path.dirname(out), exist_ok=True)
        sz = int(s.get("size") or 0) or None
        sha = ((s.get("lfs") or {}).get("sha256") or "").lower() or None
        pinned = PINNED_SHAS.get(rel_name)
        if pinned and getf is None:
            if sha and sha != pinned:
                return None, "The model file %s did not match the expected version" % rel_name
            sha = pinned
        if os.path.isfile(out) and (not sz or os.path.getsize(out) == sz):
            if not (sha and getf is None) or _sha256_file(out) == sha:
                got[0] += os.path.getsize(out)
                continue
        url = "%s/%s/resolve/%s/%s" % (HF, MODEL_REPO, MODEL_REV, urllib.parse.quote(rel_name, safe="/"))
        try:
            if getf is not None:
                getf(url, out, on_bytes)
            else:
                _download(url, out, on_bytes, expected_size=sz, expected_sha=sha)
        except Exception as e:                                              # noqa: BLE001
            return None, "The download stopped (%s). Press Fix it to carry on where it stopped" % str(e)[:100]
    return dest, None


NEED_MODEL = {"kind": "model", "line": "The object model is not on this Mac. It is a separate download of about 7.3 GB from the model's public page (research and non-commercial license). Pressing Download is your agreement to that license.",
              "button": "Download the model", "consent": True}


def _has_consent(initial):
    with _lk:
        return bool(initial or _PENDING["consent"])


def _drain_callbacks(first):
    with _lk:
        cbs = ([first] if first else []) + list(_PENDING["then"])
        _PENDING["then"] = []
        _PENDING["consent"] = False
    return cbs


def _job(consent, then):
    try:
        _set(running=True, step="looking", line="Looking for the object model and its Python on this Mac...", pct=None, need=None, error=None, done=False, t0=time.time())
        locate.auto_setup()
        d = db.get_setting("locate_model_dir", "") or ""
        py = db.get_setting("locate_worker_python", "") or ""
        cmd = db.get_setting("locate_worker_cmd", []) or []
        if not cmd and not python_ready(py):
            _set(step="python", line="Building the Python environment for the model (about 3 GB, once)...", pct=None)
            py, why = build_python(lambda ln: _set(line="Installing packages: " + ln[:90]))
            if not py:
                _set(running=False, step="needs you", need={"kind": "python", "line": why, "button": "Fix it", "consent": False}, line=why)
                return
            db.set_setting("locate_worker_python", py)
        if not d or not os.path.isdir(d):
            if not _has_consent(consent):
                _set(running=False, step="needs you", need=NEED_MODEL, line=NEED_MODEL["line"])
                return
            _set(step="download", line="Downloading the model...", pct=0.0)
            d, why = download_model(lambda p, g, t: _set(pct=round(p, 1), line="Downloading the model: %d%% (%.1f of %.1f GB)" % (p, g / 1e9, t / 1e9)))
            if not d:
                _set(running=False, step="needs you", need={"kind": "model", "line": why, "button": "Fix it", "consent": True}, line=why)
                return
            db.set_setting("locate_model_dir", d)
        okm, note, _i = locate.model_status(d)
        if not okm and note and "changed since" in note and not _has_consent(consent):   # never re-pin quietly: a changed folder may not be what was checked
            nd = {"kind": "changed", "line": "The files in the model folder changed since they were checked. If you changed them on purpose, press the button to check them again.", "button": "Check the files again", "consent": True}
            _set(running=False, step="needs you", need=nd, line=nd["line"])
            return
        if not okm:
            _set(step="checking", line="Checking the model files (one time, about a minute)...", pct=None)
            locate.pin_model(d)
        _set(running=False, step="ready", line="Object detection is set up on this Mac.", done=True, need=None, pct=100.0)
        for cb in _drain_callbacks(then):
            cb()
    except Exception as e:                                                  # noqa: BLE001
        log.exception("locate setup")
        _drain_callbacks(None)
        _set(running=False, step="needs you", error=str(e)[:200], need={"kind": "error", "line": "Setting up stopped: %s. Press Fix it to try again" % str(e)[:140], "button": "Fix it", "consent": False})


def start(consent=False, then=None):
    """Begin (or continue) the set-up in the background.  Idempotent while one runs, upgrading consent or appending follow-up callbacks."""
    with _lk:
        if STATE["running"]:
            if consent:
                _PENDING["consent"] = True
            if then:
                _PENDING["then"].append(then)
            return dict(STATE)
        _PENDING["consent"] = bool(consent)
        _PENDING["then"] = []
        STATE.update(running=True, step="looking", line="Starting...", need=None, error=None, done=False)
    threading.Thread(target=_job, args=(consent, then), daemon=True, name="locate-setup").start()
    return status()


def reset():
    with _lk:
        _PENDING["consent"] = False
        _PENDING["then"] = []
    _set(running=False, step="idle", line="", pct=None, need=None, error=None, done=False, t0=None)
