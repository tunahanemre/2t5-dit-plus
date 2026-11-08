"""Durable-write helper for the copy engine (review finding speed-8).

Two modes, setting `copy_flush`:
  per_file  the original behaviour: every copied file gets its own F_FULLFSYNC (ask the drive to empty its cache) right after it is written.
  batched   (default) every copied file gets a plain fsync (its data is handed to the drive, ~0.3 ms), and the expensive F_FULLFSYNC (drive cache flush,
            ~7 ms) is done once per `batch_bytes` written to a destination and, at the latest, in `barrier()` BEFORE the read-back phase starts.

SAFETY CONTRACT (engine.py relies on it; tests/test_flush_batched.py proves it by recording the order of calls):
  1. A file is read back, hashed, renamed to its final name and journaled 'verified' only after `barrier()` has returned for its destination, so its
     data was durably on the destination before it was ever read back. A file that `barrier()` did not see flushed in THIS process (a resumed job: the
     journal says 'written' but nobody knows if the cache ever reached the drive) is flushed there too, not trusted.
  2. The renames are made durable (`commit_renames`: fsync of every touched directory, then one F_FULLFSYNC) before the files are journaled 'verified'
     (so before any MHL and before "safe to eject"). A crash before that leaves the file journaled 'written': on resume it is read back again.
  3. A flush that fails is an error to the caller (the destination is failed), never swallowed. A volume that cannot do F_FULLFSYNC (the call is refused)
     (ENOTSUP, ENOTTY, EINVAL, ENODEV: nothing else) is demoted to per_file for the rest of the job, and everything pending on it is flushed per file at once.
"""
from __future__ import annotations
import errno, fcntl, logging, os

log = logging.getLogger("dit.flush")
_DIR_FSYNC_UNSUPPORTED = (errno.EINVAL, getattr(errno, "ENOTSUP", 45))
F_FULLFSYNC = getattr(fcntl, "F_FULLFSYNC", 51)
MODES = ("per_file", "batched")
BATCH_BYTES = 512 * 1024 * 1024          # a full drive flush at least this often while copying (bounds the work lost, and what a late failure can leave unflushed)
COMMIT_FILES = 256                       # renamed files are made durable and journaled in groups of this size


# Only these answers mean "this volume cannot do F_FULLFSYNC". Anything else (EIO, ENOSPC, ENXIO, EBADF ...) means the drive failed to flush: never swallowed.
_FULL_UNSUPPORTED = tuple(getattr(errno, n) for n in ("ENOTSUP", "EOPNOTSUPP", "ENOTTY", "EINVAL", "ENODEV") if hasattr(errno, n))


def unsupported(e):
    return isinstance(e, OSError) and e.errno in _FULL_UNSUPPORTED


def full_sync(fd):
    """Ask the drive to flush its cache to permanent storage. OSError when the volume refuses (then the caller decides)."""
    fcntl.fcntl(fd, F_FULLFSYNC)


def _fsync_path(path, flag=os.O_RDONLY):
    fd = os.open(path, flag)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _full_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            full_sync(fd)
        except OSError as e:
            if not unsupported(e):
                raise
            os.fsync(fd)
    finally:
        os.close(fd)


class Flusher:
    def __init__(self, mode="batched", batch_bytes=BATCH_BYTES, full=full_sync, fsync=os.fsync):
        self.mode = mode if mode in MODES else "batched"
        self.batch_bytes = batch_bytes
        self._full, self._fsync = full, fsync          # injectable: the tests record the order and simulate a refusing volume
        self.synced = {}                               # role -> {path}: plain-fsynced, not yet covered by a drive flush
        self.durable = {}                              # role -> {path}: covered by a drive flush in this process
        self.bytes = {}                                # role -> bytes written since the last drive flush
        self.demoted = set()                           # roles whose volume refused the batched flush: per_file from then on
        self.dirs = {}                                 # role -> {directory}: renamed into, not yet made durable
        self.fulls = 0                                 # drive flushes done (the tests and the report count them)

    # ---- while copying ---------------------------------------------------------------------------------------------
    def batched(self, role):
        return self.mode == "batched" and role not in self.demoted

    def after_write(self, role, fh, path, nbytes):
        """Called with the destination file still open, all its bytes written. Returns when the file is as durable as the mode promises."""
        fh.flush()
        if not self.batched(role):
            self._per_file(fh.fileno())
            if self.mode == "batched":                  # a demoted volume: already flushed, tell barrier(); in per_file mode barrier() does not run, nothing to remember
                self.durable.setdefault(role, set()).add(path)
            return
        self._fsync(fh.fileno())
        self.synced.setdefault(role, set()).add(path)
        self.bytes[role] = self.bytes.get(role, 0) + nbytes
        if self.bytes[role] >= self.batch_bytes:
            self._flush_role(role, fh.fileno())

    def _per_file(self, fd):
        try:
            self._full(fd)
            self.fulls += 1
        except OSError as e:
            if not unsupported(e):
                raise
            self._fsync(fd)

    def _flush_role(self, role, fd):
        """One drive flush covering everything plain-fsynced on this destination so far. A volume that refuses it is demoted and every pending file is flushed one by one."""
        pending = self.synced.get(role, set())
        try:
            self._full(fd)
            self.fulls += 1
        except OSError as e:
            if not unsupported(e):
                raise                                   # the drive failed to flush: the destination is failed, nothing is called durable
            log.warning("batched flush refused on %s (%s): back to per-file", role, e)
            self.demoted.add(role)
            for p in sorted(pending):
                _full_path(p)                           # raises when the file cannot be flushed at all: the caller fails the destination
            self.fulls += len(pending)
        self.durable.setdefault(role, set()).update(pending)
        pending.clear()
        self.bytes[role] = 0

    # ---- before the read-back -------------------------------------------------------------------------------------------
    def barrier(self, role, paths, root):
        """Everything that is about to be read back on `role` is durable when this returns. `paths` are the files the read-back will open (.partial or final);
        any of them this process did not flush itself (a resumed job) is fsynced here. Raises OSError when a flush fails."""
        if self.mode != "batched":
            return
        have = self.durable.setdefault(role, set())
        for p in paths:
            if p not in have and p not in self.synced.get(role, set()):
                try:
                    _fsync_path(p)                      # unknown history (resume): hand it to the drive now
                except FileNotFoundError:
                    continue                            # the read-back reports a missing file itself
                self.synced.setdefault(role, set()).add(p)
        if self.synced.get(role):
            fd = os.open(root, os.O_RDONLY)
            try:
                self._flush_role(role, fd)
            finally:
                os.close(fd)

    # ---- after the renames ----------------------------------------------------------------------------------------------
    def renamed(self, role, final):
        self.dirs.setdefault(role, set()).add(os.path.dirname(final))

    def commit_renames(self, role, root):
        """Make every rename since the last call durable: fsync each touched directory, then one drive flush. Raises OSError on failure; the caller must then
        NOT journal those files 'verified'."""
        ds = self.dirs.get(role)
        if not ds:
            return
        for d in sorted(ds):
            try:
                _fsync_path(d)
            except OSError as e:
                if e.errno not in _DIR_FSYNC_UNSUPPORTED:
                    raise
        fd = os.open(root, os.O_RDONLY)
        try:
            self._full(fd)
            self.fulls += 1
        except OSError as e:
            if not unsupported(e):
                raise
            self._fsync(fd)                             # a volume that cannot F_FULLFSYNC: the directories were fsynced above, that is all it offers
        finally:
            os.close(fd)
        ds.clear()
        self.durable.pop(role, None)                    # these files are final now; barrier() only needs what was flushed since the last one (the set no longer grows with the file count)



def seal_tree(root):
    """Make a folder's current contents durable: fsync every file and directory under it, then one drive flush on the volume. Used for the MHL
    (ascmhl folder, generation, chain file) so "safe to eject" is never shown before they are on the disk. Raises OSError when a flush fails."""
    for base, dirs, files in os.walk(root):
        for f in files:
            _fsync_path(os.path.join(base, f))
        try:
            _fsync_path(base)
        except OSError as e:
            if e.errno not in _DIR_FSYNC_UNSUPPORTED:
                raise
    try:
        _fsync_path(os.path.dirname(os.path.abspath(root)))     # the entry of the folder itself
    except OSError as e:
        if e.errno not in _DIR_FSYNC_UNSUPPORTED:
            raise
    fd = os.open(root, os.O_RDONLY)
    try:
        try:
            full_sync(fd)
        except OSError as e:
            if not unsupported(e):
                raise
    finally:
        os.close(fd)
