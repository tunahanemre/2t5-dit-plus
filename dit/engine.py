"""The copier: read each source file ONCE, write it to every destination, hash while reading, then re-read every
destination (cache bypassed) and compare with the source hash. A per-file journal in SQLite makes it resumable.

HARD SAFETY (offload-safety rules; a test proves the first three by forbidding the calls at run time):
  * the source is opened O_RDONLY only. No code path writes, renames, formats, erases or deletes on a card;
  * nothing is ever deleted from a destination. A file that fails read-back is MOVED into <drive>/_QUARANTINE/<ts>/ ;
  * a file is written as NAME.partial, fsynced, READ BACK and compared, and only then renamed to NAME. A crash, cable pull
    or power loss can therefore never leave a half file under a final name. A verified file is made read-only (0444) and is
    never replaced: a name clash is refused, and the job gets a new folder (see chain.unique_rel_dir);
  * a destination is re-proven (device != boot, same device as when the job started) before every file;
  * folders are created one level at a time below the proven mount root only.
"""
from __future__ import annotations
import errno, fcntl, json, os, threading, time, logging
import xxhash
from . import config, db, guard, live

log = logging.getLogger("dit.engine")
F_NOCACHE = getattr(fcntl, "F_NOCACHE", 48)
F_FULLFSYNC = getattr(fcntl, "F_FULLFSYNC", 51)


class SourceLost(Exception):
    pass


class Stopped(Exception):
    pass


class Blocked(Exception):
    pass


def new_hasher(algo):
    return xxhash.xxh128() if algo == "xxh128" else xxhash.xxh64()


def _nocache(fd):
    try:
        fcntl.fcntl(fd, F_NOCACHE, 1)
    except OSError:
        pass


def hash_file(path, algo, on_bytes=None, stop=None, meter=None, limit=None):
    """meter: a live.Meter that learns the bytes and the seconds spent inside os.read (no extra I/O). limit: MB/s ceiling for this
    read (a per-volume read limit; the wait counts as the disk's time, so a throttled disk looks as slow as it is made to be)."""
    h = new_hasher(algo)
    fd = os.open(path, os.O_RDONLY)
    t_start, got = time.monotonic(), 0
    try:
        _nocache(fd)
        while True:
            if stop is not None and stop.is_set():
                raise Stopped()
            t0 = time.monotonic()
            b = os.read(fd, config.CHUNK)
            if not b:
                break
            got += len(b)
            if limit:
                lag = got / (limit * 1e6) - (time.monotonic() - t_start)
                if lag > 0:
                    time.sleep(lag)
            if meter is not None:
                meter.add(len(b), time.monotonic() - t0)
            h.update(b)
            if on_bytes:
                on_bytes(len(b))
    finally:
        os.close(fd)
    return h.hexdigest()


def skip(name):
    return name in config.SKIP_NAMES or name.startswith(config.SKIP_PREFIX)


def list_source(root, skipped=None):
    """Regular files below root as (rel, size, mtime_ns). macOS host artefacts (._*, .DS_Store, .Spotlight-V100 ...) are skipped
    and, if a list is given, named in it."""
    out = []
    def walk(d, rel):
        try:
            ents = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError as e:
            raise SourceLost("cannot list %s: %s" % (d, e.strerror))
        for e in ents:
            if skip(e.name):
                if skipped is not None:
                    skipped.append(rel + e.name)
                continue
            r = rel + e.name
            try:
                if e.is_symlink():
                    continue
                if e.is_dir(follow_symlinks=False):
                    walk(e.path, r + "/")
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    out.append((r, st.st_size, st.st_mtime_ns))
            except OSError as ex:
                raise SourceLost("cannot read %s: %s" % (e.path, ex.strerror))
    walk(root, "")
    return out


class Progress:
    def __init__(self):
        self.lock = threading.Lock()
        self.phase = "idle"
        self.total = 0
        self.copy_done = 0
        self.verify_done = {}
        self.src_done = 0
        self.parts = 1
        self.files_total = 0
        self.files_done = 0
        self.current = ""
        self.samples = []
        self.started = time.time()
        self.tele = live.Telemetry()

    def add(self, field, n, role=None):
        with self.lock:
            if field == "copy":
                self.copy_done += n
            elif field == "verify":
                self.verify_done[role] = self.verify_done.get(role, 0) + n
            else:
                self.src_done += n
            now = time.time()
            self.samples.append((now, n))
            cut = now - 4
            while self.samples and self.samples[0][0] < cut:
                self.samples.pop(0)

    def io(self, key, n, secs):
        """A read or write of n bytes that took secs inside the call (key: src / w:ROLE / v:ROLE / vs)."""
        self.tele.meter(key).add(n, secs)

    def speed(self):
        with self.lock:
            if len(self.samples) < 2:
                return 0.0
            span = max(self.samples[-1][0] - self.samples[0][0], 0.5)
            return sum(n for _, n in self.samples) / span

    def snapshot(self):
        with self.lock:
            denom = max(self.total, 1) * max(self.parts, 1)
            done = self.copy_done + sum(self.verify_done.values()) + self.src_done
            frac = min(done / denom, 1.0) if self.total else 0.0
        sp = self.speed()
        remaining = max(denom - done, 0)
        return {"phase": self.phase, "frac": round(frac, 4), "speed": int(sp), "eta": int(remaining / sp) if sp > 1 else None,
                "files_done": self.files_done, "files_total": self.files_total, "current": self.current,
                "bytes_total": self.total, "bytes_copied": self.copy_done}


class Offload:
    """dests: {role: {'root': mount root, 'rel_dir': 'PROJECT/D01_date/CAM_OP/ROLL', 'drive_id': n}}"""

    def __init__(self, job_id, source, dests, algo="xxh64", progress=None, stop=None, hooks=None, settings=None):
        self.job_id, self.source, self.dests, self.algo = job_id, source, dests, algo
        self.progress = progress or Progress()
        self.stop = stop or threading.Event()
        self.hooks = hooks or {}
        self.settings = settings or {}
        self.devs = {}
        self.dead = {}          # role -> reason (drive gone / full): this role is out for the rest of this run
        self.source_note = None
        self.source_changed = False

    # ---- journal helpers -------------------------------------------------
    def _fd(self, rel, role, state, h=None, err=None):
        self.progress.tele.mark(rel, role, state)
        db.run("INSERT INTO job_file_dest(job_id,rel,role,state,hash,error,verified_at) VALUES(?,?,?,?,?,?,?) "
               "ON CONFLICT(job_id,rel,role) DO UPDATE SET state=excluded.state, hash=COALESCE(excluded.hash,hash), "
               "error=excluded.error, verified_at=excluded.verified_at",
               (self.job_id, rel, role, state, h, err, db.now() if state == "verified" else None))

    def _kill_role(self, role, reason):
        if role not in self.dead:
            self.dead[role] = reason
            db.event("dest_lost", "%s: %s" % (role, reason), self.job_id)
            db.run("UPDATE job_dest SET state='failed', reason=? WHERE job_id=? AND role=? AND state!='complete'",
                   (reason, self.job_id, role))

    def live_roles(self):
        return [r for r in self.dests if r not in self.dead and not self.dests[r].get("skip")]

    def _prove(self, role):
        d = self.dests[role]
        why = guard.prove(d["root"])
        if why:
            raise OSError(errno.ENODEV, why)
        if guard.dev(d["root"]) != self.devs[role]:
            raise OSError(errno.ENODEV, "volume changed under the job")

    def full(self, role):
        d = self.dests[role]
        return os.path.join(d["root"], d["rel_dir"])

    # ---- phases ----------------------------------------------------------
    def plan(self):
        for role, d in self.dests.items():
            why = guard.prove(d["root"])
            if why:
                if not d.get("skip"):
                    self._kill_role(role, why)
                continue
            self.devs[role] = guard.dev(d["root"])
        if not self.live_roles():
            raise Blocked("no usable destination: " + "; ".join("%s %s" % kv for kv in self.dead.items()))
        if self.source and os.path.isdir(self.source):
            have = {r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (self.job_id,))}
            skipped = []
            files = list_source(self.source, skipped)
            if skipped:
                db.run("UPDATE job SET notes=? WHERE id=?", (json.dumps({"skipped_host_files": skipped[:200], "skipped_count": len(skipped)}), self.job_id))
            new = [(self.job_id, rel, size, mt) for rel, size, mt in files if rel not in have]
            db.many("INSERT OR IGNORE INTO job_file(job_id,rel,size,mtime_ns) VALUES(?,?,?,?)", new)
        rows = db.q("SELECT rel,size FROM job_file WHERE job_id=?", (self.job_id,))
        for role in self.dests:
            if not self.dests[role].get("skip"):
                db.many("INSERT OR IGNORE INTO job_file_dest(job_id,rel,role) VALUES(?,?,?)", [(self.job_id, r["rel"], role) for r in rows])
        self.progress.total = sum(r["size"] for r in rows)
        self.progress.files_total = len(rows)
        for role in self.dests:
            if not self.dests[role].get("skip"):
                self.progress.tele.need[role] = self._need_bytes(role)
        db.run("UPDATE job SET total_files=?, total_bytes=? WHERE id=?", (len(rows), self.progress.total, self.job_id))
        self._space_check()

    def _need_bytes(self, role):
        return db.one("SELECT COALESCE(SUM(f.size),0) s FROM job_file f JOIN job_file_dest d ON d.job_id=f.job_id AND d.rel=f.rel "
                      "WHERE f.job_id=? AND d.role=? AND d.state IN ('pending','copying','failed','mismatch')", (self.job_id, role))["s"]

    def _space_check(self):
        margin = 1 + float(self.settings.get("free_margin", config.DEFAULTS["free_margin"]))
        for role in self.live_roles():
            need, free = self._need_bytes(role), guard.free_bytes(self.dests[role]["root"])
            if need * margin > free:
                self._kill_role(role, "not enough free space: needs %.1f GB, has %.1f GB" % (need * margin / 1e9, free / 1e9))
        if not self.live_roles():
            raise Blocked("; ".join("Copy %s %s" % kv for kv in self.dead.items()))

    def _src_for(self, rel):
        if self.source and os.path.isdir(self.source):
            p = os.path.join(self.source, rel)
            if os.path.exists(p):
                return p, True
        for role in self.dests:
            r = db.one("SELECT state FROM job_file_dest WHERE job_id=? AND rel=? AND role=?", (self.job_id, rel, role))
            if r and r["state"] == "verified" and guard.prove(self.dests[role]["root"]) is None and self.devs.get(role) is not None:
                return os.path.join(self.full(role), rel), False
        return None, False

    def _quarantine(self, role, final, rel):
        """MOVE (rename, same drive) a failed file aside. Never deletes."""
        d = self.dests[role]
        qrel = "_QUARANTINE/%s/%s" % (time.strftime("%Y%m%d-%H%M%S"), os.path.dirname(rel))
        qdir = guard.safe_mkdirs(d["root"], qrel)
        dst = os.path.join(qdir, os.path.basename(final))
        n = 0
        while os.path.exists(dst):
            n += 1; dst = os.path.join(qdir, "%s.%d" % (os.path.basename(final), n))
        os.rename(final, dst)
        db.event("quarantined", "%s %s -> %s" % (role, final, dst), self.job_id)

    def copy_all(self):
        self.progress.phase = "copying"
        self.progress.tele.phase("copy")
        files = db.q("SELECT f.rel, f.size, f.mtime_ns, f.src_hash FROM job_file f WHERE f.job_id=? ORDER BY f.rel", (self.job_id,))
        for i, f in enumerate(files):
            if self.stop.is_set():
                raise Stopped()
            rel = f["rel"]
            states = {r["role"]: r["state"] for r in db.q("SELECT role,state FROM job_file_dest WHERE job_id=? AND rel=?", (self.job_id, rel))}
            roles = [r for r in self.live_roles() if states.get(r) in ("pending", "copying", "failed", "mismatch")]
            roles = [r for r in roles if not self._adopt_existing(r, rel, f)]
            if not roles:
                self.progress.files_done += 1
                continue
            self.progress.current = rel
            self.progress.tele.begin_file(rel, f["size"], i + 1, len(files))
            src, from_card = self._src_for(rel)
            if src is None:
                raise SourceLost("neither the card nor a verified copy holds %s" % rel)
            self._copy_one(rel, f, roles, src, from_card)
            self.progress.files_done += 1
            if self.hooks.get("after_file"):
                self.hooks["after_file"](i, rel)
            if not self.live_roles():
                raise Blocked("every destination is lost: " + "; ".join("%s %s" % kv for kv in self.dead.items()))

    def _adopt_existing(self, role, rel, f):
        """A final file already there (resume after a crash between rename and journal): accept it only if it is byte-identical
        to the recorded source hash. Never replaced. Returns True when the file needs no copying for this role."""
        final = os.path.join(self.full(role), rel)
        if not os.path.lexists(final) or not f.get("src_hash"):
            return False
        try:
            got = hash_file(final, self.algo, None, self.stop)
        except OSError:
            return False
        if got == f["src_hash"]:
            self._finish_file(role, rel, final, got)
            return True
        self._fd(rel, role, "failed", None, "name clash: a different file already has this name; it was not replaced")
        return True                       # nothing to copy: the clash is recorded and the role stays incomplete

    def _finish_file(self, role, rel, final, digest):
        try:
            os.chmod(final, 0o444)
        except OSError:
            pass
        self._fd(rel, role, "verified", digest, None)
        from . import audit
        audit.log("copy_verified", job=self.job_id, role=role, rel=rel, hash=digest, algo=self.algo)

    def _copy_one(self, rel, f, roles, src, from_card):
        outs = {}
        for role in roles:
            d = self.dests[role]
            final = os.path.join(self.full(role), rel)
            try:
                self._prove(role)
                guard.safe_mkdirs(d["root"], d["rel_dir"] + "/" + os.path.dirname(rel))
                if os.path.lexists(final):
                    raise OSError(errno.EEXIST, "name clash: %s already exists and is never replaced" % rel)
                fh = open(final + ".partial", "wb")
                self._fd(rel, role, "copying")
                outs[role] = [fh, final + ".partial", final]
            except Exception as e:
                self._file_fail(role, rel, e)
        if not outs:
            return
        h = new_hasher(self.algo)
        try:
            fd = os.open(src, os.O_RDONLY)
        except OSError as e:
            for role, o in outs.items():
                o[0].close()
            raise SourceLost("cannot open %s: %s" % (src, e.strerror))
        _nocache(fd)
        tele = self.progress.tele
        sent = {}
        t_file = time.monotonic()
        try:
            while True:
                if self.stop.is_set():
                    raise Stopped()
                t0 = time.monotonic()
                try:
                    buf = os.read(fd, config.CHUNK)
                except OSError as e:
                    raise SourceLost("read error on %s: %s" % (rel, e.strerror))
                if not buf:
                    break
                tele.meter("src").add(len(buf), time.monotonic() - t0)
                h.update(buf)
                for role in list(outs):
                    t1 = time.monotonic()
                    try:
                        outs[role][0].write(buf)
                        sent[role] = sent.get(role, 0) + len(buf)
                        lim = self.dests[role].get("limit_mbs")
                        if lim:                                   # a per-volume write limit (also the test's throttled destination)
                            lag = sent[role] / (lim * 1e6) - (time.monotonic() - t_file)
                            if lag > 0:
                                time.sleep(lag)
                        tele.meter("w:" + role).add(len(buf), time.monotonic() - t1)
                    except OSError as e:
                        outs[role][0].close()
                        del outs[role]
                        self._file_fail(role, rel, e)
                self.progress.add("copy", len(buf))
                tele.file_bytes(len(buf))
                if not outs:
                    break
        except BaseException:
            for o in outs.values():
                try: o[0].close()
                except OSError: pass
            raise
        finally:
            os.close(fd)
        digest = h.hexdigest()
        known = f.get("src_hash")
        if known and digest != known:
            self.source_changed = True
            self.source_note = "%s differs from the first copy (card changed or read error); not trusted" % rel
            for role, o in outs.items():
                o[0].close()
                self._fd(rel, role, "failed", None, "source differs from first copy")
            return
        if not known:
            db.run("UPDATE job_file SET src_hash=?, state='hashed' WHERE job_id=? AND rel=?", (digest, self.job_id, rel))
        for role, o in outs.items():
            fh, tmp, final = o
            try:
                t_sync = time.monotonic()
                fh.flush()
                try:
                    fcntl.fcntl(fh.fileno(), F_FULLFSYNC)
                except OSError:
                    os.fsync(fh.fileno())
                fh.close()
                tele.meter("w:" + role).add(0, time.monotonic() - t_sync)
                if f.get("mtime_ns"):
                    os.utime(tmp, ns=(f["mtime_ns"], f["mtime_ns"]))
                self._fd(rel, role, "written", digest, None)            # still NAME.partial: not final until read back
                if self.hooks.get("after_copy"):
                    self.hooks["after_copy"](role, rel, tmp)
            except Exception as e:
                self._file_fail(role, rel, e)

    def _file_fail(self, role, rel, e):
        msg = getattr(e, "strerror", None) or str(e)
        self._fd(rel, role, "failed", None, msg)
        if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.ENODEV, errno.ENOENT, errno.EIO, errno.ENXIO, errno.EROFS, errno.EDQUOT):
            self._kill_role(role, "%s (%s)" % (msg, rel))
        elif isinstance(e, guard.GuardError):
            self._kill_role(role, str(e))

    def verify_all(self):
        self.progress.phase = "verifying"
        self.progress.tele.phase("verify")
        self.progress.parts = 1 + len(self.dests) + (1 if self.settings.get("source_verify", True) else 0)
        errs = []
        def one(role):
            rows = db.q("SELECT d.rel, d.hash FROM job_file_dest d WHERE d.job_id=? AND d.role=? AND d.state IN ('written','copied') ORDER BY d.rel", (self.job_id, role))
            for r in rows:
                if self.stop.is_set():
                    return
                final = os.path.join(self.full(role), r["rel"])
                path = final + ".partial"
                try:
                    if not os.path.exists(path) and os.path.exists(final):
                        path = final                          # already renamed before the journal caught up
                except OSError:
                    pass
                try:
                    self._prove(role)
                    self.progress.tele.vfile[role] = r["rel"]
                    got = hash_file(path, self.algo, lambda n: self.progress.add("verify", n, role), self.stop,
                                    meter=self.progress.tele.meter("v:" + role), limit=self.dests[role].get("limit_mbs"))
                except Stopped:
                    return
                except OSError as e:
                    self._fd(r["rel"], role, "failed", None, "read-back failed: %s" % (e.strerror or e))
                    self._kill_role(role, "read-back failed: %s" % (e.strerror or e))
                    return
                if got == r["hash"]:
                    try:
                        if path != final:
                            if os.path.lexists(final):
                                raise OSError(errno.EEXIST, "name clash at rename: %s not replaced" % r["rel"])
                            os.rename(path, final)
                        self._finish_file(role, r["rel"], final, got)
                    except OSError as e:
                        self._fd(r["rel"], role, "failed", None, e.strerror or str(e))
                else:
                    try:
                        self._quarantine(role, path, self.dests[role]["rel_dir"] + "/" + r["rel"])
                    except OSError:
                        pass
                    self._fd(r["rel"], role, "mismatch", None, "read-back hash %s != source %s (file moved to _QUARANTINE)" % (got, r["hash"]))
        ts = [threading.Thread(target=one, args=(r,), daemon=True) for r in self.live_roles()]
        for t in ts: t.start()
        for t in ts: t.join()
        if self.stop.is_set():
            raise Stopped()

    def source_verify(self):
        """Re-read the card and compare with the hash taken during the copy. True/False, or None when skipped."""
        if not self.settings.get("source_verify", True) or not self.source or not os.path.isdir(self.source):
            return None
        self.progress.phase = "source check"
        bad = []
        try:
            for r in db.q("SELECT rel,src_hash FROM job_file WHERE job_id=? AND src_hash IS NOT NULL ORDER BY rel", (self.job_id,)):
                got = hash_file(os.path.join(self.source, r["rel"]), self.algo, lambda n: self.progress.add("src", n), self.stop,
                                meter=self.progress.tele.meter("vs"))
                if got != r["src_hash"]:
                    bad.append(r["rel"])
        except Stopped:
            raise
        except OSError:
            self.source_note = "source check skipped: the card was removed or unreadable"
            return None
        if bad:
            self.source_note = "source re-read differs from the copy hash for %d file(s): %s" % (len(bad), ", ".join(bad[:5]))
            return False
        return True

    def run(self):
        """Copy -> verify (-> retry bad files, max 2 rounds) -> source check. Raises SourceLost / Stopped / Blocked."""
        self.plan()
        rounds = 0
        while True:
            self.copy_all()
            self.verify_all()
            bad = db.q("SELECT 1 FROM job_file_dest WHERE job_id=? AND state IN ('mismatch','failed','pending','copying') "
                       "AND role IN (%s)" % ",".join("?" * len(self.live_roles())), [self.job_id] + self.live_roles()) if self.live_roles() else []
            if not bad or rounds >= 2 or not self.live_roles():
                break
            rounds += 1
            db.event("retry", "round %d" % rounds, self.job_id)
        return self.source_verify()

    # ---- results ---------------------------------------------------------
    def dest_summary(self, role):
        c = {r["state"]: r["n"] for r in db.q("SELECT state, COUNT(*) n FROM job_file_dest WHERE job_id=? AND role=? GROUP BY state", (self.job_id, role))}
        total = sum(c.values())
        return {"total": total, "verified": c.get("verified", 0), "states": c, "complete": total > 0 and c.get("verified", 0) == total}
