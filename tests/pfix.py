"""Fixtures for the player / dailies / power tests: a data layer with REAL numbered media written into the sandbox, the drive guard relaxed for the test folders (they are not
mounted volumes), the battery pinned to 'on AC' unless a test says otherwise."""
import os, shutil, threading, types
_PREBUILT = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/player/bin/braw2raw"        # built once from tools/braw2raw.cpp (test_braw_helper_builds compiles it again for real)
if os.path.isfile(_PREBUILT):
    os.environ.setdefault("DIT_BRAW2RAW", _PREBUILT)
import pytest
from helpers_lite import lite
import avsynth as S
import pmedia as M
from dit import proxy, dailies, db, power, decoders


@pytest.fixture
def pj(lite, monkeypatch):
    monkeypatch.setattr(proxy, "_prove", lambda root: None)
    monkeypatch.setattr(dailies, "_dest_guard", lambda root: None)
    monkeypatch.setattr(power, "FAKE", {"pct": 90, "ac": True, "charging": False, "has_battery": True})
    power._cache["v"] = None
    db.set_setting("make_proxies", False)           # the tests queue by hand
    db.set_setting("proxy_since", db.now())

    class P:
        pass
    p = P()
    p.lite, p.root = lite, lite.root
    p.hub = types.SimpleNamespace(running={})

    def add(card, files, project=None):
        """files {rel: kwargs for pmedia.make_numbered} -> job id (the real clipmeta.build ran on it)."""
        root = os.path.join(lite.root, card)
        for rel, kw in files.items():
            (M.make_bars if kw.pop("bars", False) else M.make_numbered)(os.path.join(root, rel), **kw)
        return S.make_job(root, card, list(files))

    def add_files(card, files):
        """files {rel: source path to copy} -> job id."""
        root = os.path.join(lite.root, card)
        for rel, src in files.items():
            os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
            shutil.copy(src, os.path.join(root, rel))
        return S.make_job(root, card, list(files))

    def add_links(card, files):
        """files {rel: real file} -> job id. The big camera files (hundreds of MB of RAW) are hard-linked, not copied (copied only when the sample sits on another volume).
        Never a symlink: the copy-folder guard (avsync.media_path) refuses a file whose real path leaves the destination, so a symlinked card read as 'not on a connected drive'."""
        root = os.path.join(lite.root, card)
        for rel, src in files.items():
            dst = os.path.join(root, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy(src, dst)
        return S.make_job(root, card, list(files))

    def worker():
        wk = dailies.Worker(p.hub)
        return wk

    p.add, p.add_files, p.add_links, p.worker = add, add_files, add_links, worker
    yield p
    dailies.WORKER = None


def drain(wk):
    """Run the queue synchronously until nothing is left to claim. -> clips made."""
    n = 0
    while True:
        got = wk.claim()
        if not got:
            return n
        wk.work(*got)
        n += 1
