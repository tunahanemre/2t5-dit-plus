"""One small atomic JSON write for state files that must never be torn (the format marker and quarantine): unique temp file in the same folder, full flush to the drive, then rename over the target.
A rename within one folder replaces the target in one step on macOS. Nothing is deleted here."""
from __future__ import annotations
import json, os, tempfile

_F_FULLFSYNC = getattr(__import__("fcntl"), "F_FULLFSYNC", None)


def _full_sync(fd):
    """macOS: os.fsync does not flush the drive's own cache; F_FULLFSYNC does. Falls back to fsync where it is not available."""
    if _F_FULLFSYNC is not None:
        try:
            import fcntl
            fcntl.fcntl(fd, _F_FULLFSYNC)
            return
        except OSError:
            pass
    os.fsync(fd)


def write_json(path, obj):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".tmp-", dir=folder)      # unique per call: two threads writing one file never share a temp name
    try:
        os.chmod(tmp, 0o644)
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, sort_keys=True)
            f.flush()
            _full_sync(f.fileno())
        os.rename(tmp, path)
    except BaseException:
        raise                                     # a failed write leaves its unique ".tmp-" file behind: nothing in this package deletes (tests/test_scenarios.py::test_static_no_delete_or_format_code_in_the_package)
    try:
        dfd = os.open(folder, os.O_RDONLY)
        try:
            _full_sync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass
