"""One small atomic JSON write for state files that must never be torn (the format marker and quarantine): temp file in the same folder, fsync, then rename over the target.
A rename within one folder replaces the target in one step on macOS. Nothing is deleted here."""
from __future__ import annotations
import json, os


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "w") as f:
        json.dump(obj, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.rename(tmp, path)
