"""The fence the standalone apps (2T5 Player+, 2T5 Sync+) share. Both run their own private copy of this server as a child of their shell; this module is what keeps that
copy away from everything that belongs to 2T5 DIT+ (its data folder, state database, audit log, secrets, replication peer, decoder folder).

* `fence(root)` is a boot assertion: every path-valued config attribute resolves INSIDE the app's own folder, none of DIT+'s names is the app folder, no replication peer, no guarded volume.
* `scope_decoders(root)` makes the RED / ARRI decoders come from the app's own folder only (never `~/.2t5-dit`, never DIT+'s decoder folder).
* `brand(data, kind)` renames the two UI pages to the standalone names (2T5 Player+, 2T5 Sync+) while they are served; the files themselves stay as they are in the embedded copies.

Nothing here runs unless DIT_STANDALONE_APP=1 (set by the standalone shells only), so DIT+ and its embedded companions behave exactly as before.
"""
from __future__ import annotations
import os

from . import config

DIT_FOLDER_NAMES = ("2T5 DIT+", "2T5-DIT", "2T5-DIT-state", "2T5 DIT+ Sync")      # a standalone app must never be pointed at one of these


def inside(path, root):
    try:
        p, r = os.path.realpath(path), os.path.realpath(root)
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def fence(root, label):
    """Raise RuntimeError (the server then refuses to start) when anything this process may write or read as its own state is outside `root`."""
    if not root:
        raise RuntimeError("DIT_STANDALONE_DIR is not set")
    if os.path.basename(os.path.realpath(root)) in DIT_FOLDER_NAMES:
        raise RuntimeError("the %s folder is a 2T5 DIT+ folder" % label)
    for name, p in (("DIT_DATA", config.DATA), ("DIT_STATE_DIR", config.STATE_DIR), ("the database", config.db_path()), ("the app folder", root),
                    ("the secrets file", config.SECRETS), ("the replication token file", config.REPL_TOKEN_FILE), ("the private folder", config.PRIVATE_DIR)):
        if not inside(p, root):
            raise RuntimeError("%s (%s) is outside the %s folder %s" % (name, p, label, root))
    if config.DATA_GUARD:
        raise RuntimeError("DIT_DATA_GUARD must not be set for %s" % label)
    if config.PEER:
        raise RuntimeError("DIT_PEER must not be set for %s" % label)


def scope_decoders(root):
    """The decoder folders searched are the bundled (empty) one and the app's own `decoders/`: a RED / ARRI tool installed for DIT+ is not borrowed."""
    from . import decoders
    own = os.path.join(root, "decoders")
    os.environ["DIT_DECODERS_DIR"] = own
    decoders.DECODER_DIRS = [os.path.join(decoders._APP, "vendor", "decoders"), own]


PLAYER = ((b"2T5 DIT+ Player", b"2T5 Player+"), (b"DIT+ Player", b"Player+"))
SYNC = ((b"2T5 SYNC+", b"2T5 Sync+"), (b"SYNC+", b"Sync+"))
# The embedded Sync+ page says "2T5 DIT+ is not set up ... Open 2T5 DIT+" when its service is down. A standalone app has no DIT+ to open, so those three lines are replaced first.
SYNC_JS = ((b"2T5 DIT+ is not set up on this Mac yet. Open 2T5 DIT+ once to set it up, then open SYNC+ again.", b"The Sync+ service did not start. Quit Sync+ and open it again."),
           (b"text: 'Open 2T5 DIT+'", b"text: 'Try again'"), (b"toast('Open 2T5 DIT+ from your Applications folder.', 4000)", b"toast('Quit Sync+ and open it again.', 4000)")) + SYNC
BRANDED = {"standalone.html": PLAYER, "solo.js": PLAYER, "sync-plus.html": SYNC, "sync-plus.js": SYNC_JS}


def brand(name, data):
    """-> data with the standalone display names, for the few UI files that carry the embedded names; any other file is returned as it is."""
    for a, b in BRANDED.get(name, ()):
        data = data.replace(a, b)
    return data
