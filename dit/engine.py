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
import concurrent.futures, errno, fcntl, hashlib, json, os, threading, time, logging
import xxhash
from . import config, db, flush, guard, live

log = logging.getLogger("dit.engine")
F_NOCACHE = getattr(fcntl, "F_NOCACHE", 48)
F_FULLFSYNC = getattr(fcntl, "F_FULLFSYNC", 51)
SYNC_CHUNK = 64 * 1024 * 1024                                         # a destination file is fsynced every 64 MB so the live write rate is bytes that reached the disk


class SourceLost(Exception):
    pass


class Stopped(Exception):
    pass


def missing_files(job_id, role):
    return [r["rel"] for r in db.q("SELECT f.rel FROM job_file f WHERE f.job_id=? AND NOT EXISTS (SELECT 1 FROM job_file_dest x WHERE x.job_id=f.job_id AND x.rel=f.rel AND x.role=? AND x.state IN ('verified','skipped'))", (job_id, role))]


def known_files_for(job_id):
    """{(rel, size, mtime_ns): earlier job id} for files of this card already verified in an earlier job of the same project (same volume, same name, size and modified time)."""
    j = db.one("SELECT project_id, source_uuid, source_name FROM job WHERE id=?", (job_id,))
    if not j:
        return {}
    same = "j.source_uuid=?" if j.get("source_uuid") else "j.source_name=?"
    key = j.get("source_uuid") or j.get("source_name")
    out = {}
    for r in db.q("SELECT f.rel, f.size, f.mtime_ns, f.job_id jid FROM job_file f JOIN job j ON j.id=f.job_id WHERE j.project_id=? AND j.id!=? AND %s AND j.state IN ('done','one_copy') "
                  "AND EXISTS (SELECT 1 FROM job_file_dest d WHERE d.job_id=f.job_id AND d.rel=f.rel AND d.state='verified') ORDER BY f.job_id" % same, (j["project_id"], job_id, key)):
        out[(r["rel"], r["size"], r["mtime_ns"])] = r["jid"]
    return out


def is_partial_job(job_id):
    """a job made to copy only the NEW files of a card an earlier verified job already holds (guess_json.partial_of): the files that earlier job holds are never 'unseen' by it."""
    j = db.one("SELECT guess_json FROM job WHERE id=?", (job_id,))
    try:
        return bool(j and json.loads(j.get("guess_json") or "{}").get("partial_of"))
    except Exception:
        return False


def card_unseen_files(job_id, source, files=None):
    """Files on the mounted card that the job does not know yet (the card went back into the camera and more was shot). Files an earlier verified job already
    holds are not counted when duplicates are switched off (the same rule engine.plan applies). [] when the card is not mounted.
    `files` is a listing the caller already made ([(rel, size, mtime_ns)]): the card is then not walked again."""
    if not source or not os.path.isdir(source):
        return []
    have = {r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (job_id,))}
    files = [f for f in (list_source(source, []) if files is None else files) if f[0] not in have]
    if files and (not db.get_setting("allow_duplicates", config.DEFAULTS["allow_duplicates"]) or is_partial_job(job_id)):
        known = known_files_for(job_id)
        files = [f for f in files if f not in known]
    return [f[0] for f in files]


def card_changes(job_id, source, deadline=None, cap=300000, with_files=False, shared=False):
    """The card against what this job copied, by NAME, SIZE and MODIFIED TIME (card_unseen_files compares names only, so a card formatted and shot again with reused
    names read as clean). -> {"new": [rel], "changed": [rel], "missing_on_card": n, "n_card": n}. No duplicate filter: a known file elsewhere is still not covered by THIS job.
    Raises ListUnfinished (deadline / cap), SourceLost, OSError."""
    have = {r["rel"]: (r["size"], r["mtime_ns"]) for r in db.q("SELECT rel,size,mtime_ns FROM job_file WHERE job_id=?", (job_id,))}
    files = shared_listing(source, None, deadline=deadline, cap=cap, low_priority=True) if shared else list_source(source, [], deadline=deadline, cap=cap)
    new, changed = [], []
    seen = set()
    for rel, size, mt in files:
        seen.add(rel)
        h = have.get(rel)
        if h is None:
            new.append(rel)
        elif h[0] != size or (h[1] is not None and h[1] != mt):
            changed.append(rel)
    out = {"new": new, "changed": changed, "missing_on_card": sum(1 for r in have if r not in seen), "n_card": len(files)}
    if with_files:
        out["files"] = files
    return out


class Blocked(Exception):
    pass


class Halted(Exception):
    """Careful mode gave up on the card after repeated unreadable files: the job waits for the owner (Retry), it is not resumed by itself."""


class Unreadable(Exception):
    """One source file cannot be read (bad sector, stalled device). The file is skipped ONCE and logged; the card is never hammered."""


# The names of these two switches in Setup (ui/rules.js). A Blocked message must tell the user the words they will actually see (tests/test_public_defaults.py checks them).
LABEL_DUPLICATES = "Copy files that were offloaded before"
LABEL_PARTIAL = "Continue a partly offloaded card"
ALGOS = ("xxh64", "xxh128", "md5", "sha1")      # what ASC MHL records; studios and streamers often ask for MD5 or SHA-1 in the MHL


def new_hasher(algo):
    """A hasher for one of ALGOS. An unknown name is refused: a delivery spec that asks for MD5 must never silently get xxh64."""
    if algo == "xxh64": return xxhash.xxh64()
    if algo == "xxh128": return xxhash.xxh128()
    if algo == "md5": return hashlib.md5()
    if algo == "sha1": return hashlib.sha1()
    raise ValueError("unknown checksum type %r (use one of: %s)" % (algo, ", ".join(ALGOS)))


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


class ListUnfinished(Exception):
    """list_source gave up: the deadline or the file cap was reached (the card re-check reports this as 'unfinished', never as clean)."""


COUNTERS = {"walks": 0, "reused": 0, "low_walks": 0}            # card walks done / avoided (tests and the perf measurement read these)
LIST_CACHE_MAX_AGE = 30.0                                      # seconds a finished walk of a READ-ONLY card may serve the copy job / the plug-in re-check
LIST_CACHE_REQUIRE_RO = True                                   # a writable card could have changed since: it is always walked again
SETTLE_S = 3.0                                                 # the low-priority walk first gives the copy job this long to start its own listing, then reuses it
_lcache: dict = {}
_inflight: dict = {}
_lmeta = threading.Lock()


def _is_ro(root):
    try:
        return bool(os.statvfs(root).f_flag & os.ST_RDONLY)
    except OSError:
        return False


class low_io:
    """Context manager: the calling THREAD reads at throttled disk priority (macOS setiopolicy_np IOPOL_THROTTLE, thread scope) so a background walk of a card never competes with
    the copy for the reader. A no-op where the call does not exist. `applied` says whether the OS accepted it."""
    IOPOL_TYPE_DISK, IOPOL_SCOPE_THREAD, IOPOL_DEFAULT, IOPOL_THROTTLE = 0, 2, 0, 3

    def __enter__(self):
        self.applied = False
        try:
            import ctypes
            self.fn = ctypes.CDLL(None, use_errno=True).setiopolicy_np
            self.applied = self.fn(self.IOPOL_TYPE_DISK, self.IOPOL_SCOPE_THREAD, self.IOPOL_THROTTLE) == 0
        except (OSError, AttributeError):
            pass
        return self

    def __exit__(self, *exc):
        if self.applied:
            try:
                self.fn(self.IOPOL_TYPE_DISK, self.IOPOL_SCOPE_THREAD, self.IOPOL_DEFAULT)
            except Exception:
                pass
        return False


def _token(root):
    """Identity of the mounted volume's root: another card put in the same mount point (same name) has another device / inode / time, so it never reads the last card's walk."""
    try:
        st, vf = os.stat(root), os.statvfs(root)
        return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, vf.f_blocks, vf.f_files)      # capacity: a different card in the same slot differs here even when a reader reuses the device number (free space is left out: it moves on a busy volume)
    except OSError:
        return None


def _fresh(key, max_age, cap):
    c = _lcache.get(key)
    if c and time.time() - c["at"] <= max_age and (cap is None or len(c["files"]) <= cap) and c["tok"] is not None and c["tok"] == _token(key):
        return c
    return None


def shared_listing(root, skipped=None, deadline=None, cap=None, low_priority=False, max_age=None):
    """ONE walk of a card for everyone who needs its file list at about the same time (the copy job's plan and the plug-in re-check used to walk it twice, side by side).
    A finished walk of a read-only card is kept for LIST_CACHE_MAX_AGE seconds and handed to the next caller; the copy job (normal priority) walks at once and publishes its
    walk; the re-check (low_priority) waits up to SETTLE_S for the copy job to start, then reuses that walk, and only when none comes walks itself at throttled disk priority
    with pauses. -> [(rel, size, mtime_ns)]. Raises ListUnfinished / SourceLost like list_source."""
    key = os.path.realpath(root)
    age = LIST_CACHE_MAX_AGE if max_age is None else max_age

    def use(c):
        COUNTERS["reused"] += 1
        if skipped is not None:
            skipped.extend(c["skipped"])
        return list(c["files"])

    if low_priority:
        t_end = time.time() + SETTLE_S
        while True:
            with _lmeta:
                c, ev = _fresh(key, age, cap), _inflight.get(key)
            if c:
                return use(c)
            if ev is not None:
                ev.wait(max(0.0, (deadline or time.time() + 60) - time.time()))
                with _lmeta:
                    c = _fresh(key, age, cap)
                if c:
                    return use(c)
                break
            if time.time() >= t_end:
                break
            time.sleep(0.05)
    else:
        with _lmeta:
            c = _fresh(key, age, cap)
            if c:
                return use(c)
            ev = _inflight.setdefault(key, threading.Event()) if age > 0 else None
    sk = []
    tok0 = _token(root)
    try:
        if low_priority:
            with low_io():
                files = list_source(root, sk, deadline, cap, pause_every=1000)
            COUNTERS["low_walks"] += 1
        else:
            files = list_source(root, sk, deadline, cap)
        COUNTERS["walks"] += 1
        if (not LIST_CACHE_REQUIRE_RO or _is_ro(root)) and age > 0:
            with _lmeta:
                _lcache[key] = {"files": files, "skipped": sk, "at": time.time(), "tok": tok0 if tok0 == _token(root) else None}
    finally:
        if not low_priority and age > 0:
            with _lmeta:
                e = _inflight.pop(key, None)
            if e is not None:
                e.set()
    if skipped is not None:
        skipped.extend(sk)
    return list(files)


def forget_listing(root=None):
    """Drop the kept walk of one card (it was unplugged / re-plugged) or of all."""
    with _lmeta:
        if root is None:
            _lcache.clear()
        else:
            _lcache.pop(os.path.realpath(root), None)


def list_source(root, skipped=None, deadline=None, cap=None, pause_every=0):
    """Regular files below root as (rel, size, mtime_ns). macOS host artefacts (._*, .DS_Store, .Spotlight-V100 ...) are skipped
    and, if a list is given, named in it. deadline (time.time() value) / cap (file count): raise ListUnfinished when passed.
    pause_every: sleep a few ms every that many directory entries (a background walk that must not starve the copy)."""
    out = []
    seen = [0]
    def walk(d, rel):
        if (deadline and time.time() > deadline) or (cap and len(out) > cap):
            raise ListUnfinished("the card listing did not finish in time")
        if pause_every:
            seen[0] += 1
            if seen[0] % 50 == 0:
                time.sleep(0.003)
        try:
            ents = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError as e:
            raise SourceLost("cannot list %s: %s" % (d, e.strerror or e))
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
                raise SourceLost("cannot read %s: %s" % (e.path, ex.strerror or ex))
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
        self.only = None                 # a set of roles: the current pass touches only these (cascade passes)
        self.prefer_copy = False         # read from a verified copy instead of the card
        self.consec = 0                  # unreadable files in a row
        self.skipped = {}
        self.hung = False
        self.stall = float(self.settings.get("stall_secs") or 0)
        self.settle = float(self.settings.get("settle_secs") or 0)
        self.source_dev = None
        self.source_unreadable = False
        mode = self.settings.get("copy_flush") or db.get_setting("copy_flush", config.DEFAULTS["copy_flush"])
        self.flusher = flush.Flusher(mode)           # copy_flush = per_file | batched (default batched)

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
        return [r for r in self.dests if r not in self.dead and not self.dests[r].get("skip") and (self.only is None or r in self.only)]

    def _prove(self, role):
        d = self.dests[role]
        why = guard.prove(d["root"], uuid_check=False)       # per file: cheap; the plan proved the UUID once and the device id is compared below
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
            try:
                self.source_dev = os.stat(self.source).st_dev
            except OSError:
                pass
            have = {r["rel"] for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (self.job_id,))}
            skipped = []
            files = shared_listing(self.source, skipped)                   # the plug-in re-check may already have walked this card a moment ago (read-only card only): one walk, not two
            if skipped:
                db.run("UPDATE job SET notes=? WHERE id=?", (json.dumps({"skipped_host_files": skipped[:200], "skipped_count": len(skipped)}), self.job_id))
            if (not have or self.settings.get("partial_job")) and files and not (self.settings.get("allow_duplicates", config.DEFAULTS["allow_duplicates"]) and self.settings.get("allow_partial", config.DEFAULTS["allow_partial"])):      # partial_job: a job made to copy only the NEW files filters on every plan, a resume included
                known = self._known_files()
                dup = [(rel, size, mt) for rel, size, mt in files if (rel, size, mt) in known]
                if dup:
                    other = sorted({known[(r, s_, m_)] for r, s_, m_ in dup})
                    if len(dup) == len(files):
                        if not self.settings.get("allow_duplicates", config.DEFAULTS["allow_duplicates"]):
                            raise Blocked("duplicate card: all %d files were already offloaded and verified in job %s. In Setup, switch on '%s' to copy them again." % (len(files), ", ".join(map(str, other)), LABEL_DUPLICATES))
                    elif not self.settings.get("allow_duplicates", config.DEFAULTS["allow_duplicates"]):
                        if not self.settings.get("allow_partial", config.DEFAULTS["allow_partial"]):
                            raise Blocked("%d of %d files were already offloaded and verified in job %s. In Setup, switch on '%s' to copy only the new ones, or '%s' to copy everything." % (len(dup), len(files), ", ".join(map(str, other)), LABEL_PARTIAL, LABEL_DUPLICATES))
                        files = [f for f in files if f not in dup]                 # partial: only what is new
                        db.event("partial_offload", "%d file(s) already offloaded in job %s were not copied again" % (len(dup), ", ".join(map(str, other))), self.job_id)
            new = [(self.job_id, rel, size, mt) for rel, size, mt in files if rel not in have]
            db.many("INSERT OR IGNORE INTO job_file(job_id,rel,size,mtime_ns) VALUES(?,?,?,?)", new)
        rows = db.q("SELECT rel,size FROM job_file WHERE job_id=?", (self.job_id,))
        for role in list(self.dests):                      # a copy that was complete but has not got every file the job now knows (a resumed card with new clips) is reopened
            d = self.dests[role]
            if not d.get("skip"):
                continue
            miss = self.missing_on(role)
            if not miss:
                continue
            db.many("INSERT OR IGNORE INTO job_file_dest(job_id,rel,role) VALUES(?,?,?)", [(self.job_id, r, role) for r in miss])
            why = guard.prove(d["root"])
            if why:
                db.run("UPDATE job_dest SET state='missing', reason=? WHERE job_id=? AND role=?", ("%d new file(s) on the card are not on this copy yet: %s" % (len(miss), why), self.job_id, role))
                continue
            d["skip"] = False; self.devs[role] = guard.dev(d["root"])
            db.run("UPDATE job_dest SET state='pending', reason=NULL WHERE job_id=? AND role=?", (self.job_id, role))
            db.event("copy_reopened", "copy %s gets %d new file(s) from the resumed card" % (role, len(miss)), self.job_id)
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

    def missing_on(self, role):
        """Files the job knows that this copy has not verified (or knowingly skipped as unreadable). A complete flag is only trusted when this is empty (audit C1)."""
        return missing_files(self.job_id, role)

    def _need_bytes(self, role):
        return db.one("SELECT COALESCE(SUM(f.size),0) s FROM job_file f JOIN job_file_dest d ON d.job_id=f.job_id AND d.rel=f.rel "
                      "WHERE f.job_id=? AND d.role=? AND d.state IN ('pending','copying','failed','mismatch')", (self.job_id, role))["s"]

    def reserve_bytes(self, role):
        by = self.settings.get("reserve_gb_by_role") or {}
        gb = by.get(role, self.settings.get("reserve_gb", config.DEFAULTS["reserve_gb"]))
        return float(gb or 0) * 1e9

    def space_table(self):
        """One row per destination: free now, still to write, free AFTER the copy, the reserve and whether the copy may go ahead."""
        margin = 1 + float(self.settings.get("free_margin", config.DEFAULTS["free_margin"]))
        rows = []
        for role in self.live_roles():
            need, free = self._need_bytes(role), guard.free_bytes(self.dests[role]["root"])
            after = free - need * margin
            rows.append({"role": role, "free": free, "need": need, "after": after, "reserve": self.reserve_bytes(role), "ok": after >= self.reserve_bytes(role) and need * margin <= free})
        return rows

    def _space_check(self):
        for r in self.space_table():
            if not r["ok"]:
                if r["need"] * (1 + float(self.settings.get("free_margin", config.DEFAULTS["free_margin"]))) > r["free"]:
                    self._kill_role(r["role"], "not enough free space: needs %.1f GB, has %.1f GB" % (r["need"] * (1 + float(self.settings.get("free_margin", config.DEFAULTS["free_margin"]))) / 1e9, r["free"] / 1e9))
                else:
                    self._kill_role(r["role"], "Free After Copy is %.2f GB, below the %.2f GB reserve for this copy: needs %.1f GB, has %.1f GB" % (max(r["after"], 0) / 1e9, r["reserve"] / 1e9, r["need"] / 1e9, r["free"] / 1e9))
        if not self.live_roles():
            raise Blocked("; ".join("Copy %s %s" % kv for kv in self.dead.items()))

    def _known_files(self):
        return known_files_for(self.job_id)

    def _src_for(self, rel):
        if not self.prefer_copy and self.source and os.path.isdir(self.source):
            p = os.path.join(self.source, rel)
            if os.path.exists(p):
                return p, True
        for role in self.dests:
            r = db.one("SELECT state FROM job_file_dest WHERE job_id=? AND rel=? AND role=?", (self.job_id, rel, role))
            if r and r["state"] == "verified" and not self.dests[role].get("cascade") and guard.prove(self.dests[role]["root"], uuid_check=False) is None and self.devs.get(role) is not None:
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
        if not os.path.lexists(final):
            return False
        want = f.get("src_hash")
        if not want:
            # the journal lost its last rows (power cut) but the finished, renamed file is on disk: compare it with the card, or with a verified copy, instead of refusing as a name clash
            src, _from_card = self._src_for(rel)
            if src is None or src == final:
                return False
            try:
                want = hash_file(src, self.algo, None, self.stop)
            except OSError:
                return False
            db.run("UPDATE job_file SET src_hash=? WHERE job_id=? AND rel=? AND src_hash IS NULL", (want, self.job_id, rel))
        try:
            got = hash_file(final, self.algo, None, self.stop)
        except OSError:
            return False
        if got == want:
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

    # ---- careful reading: one place every source read goes through ---------------------------------------------
    def _read_raw(self, fd, rel):
        return os.read(fd, config.CHUNK)

    def _source_alive(self):
        """Is the card still mounted and the same device? Asked only after a failed read, with a time limit (a wedged device can block a stat)."""
        if not self.source:
            return True
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            fut = ex.submit(lambda: os.path.isdir(self.source) and (self.source_dev is None or os.stat(self.source).st_dev == self.source_dev))
            return bool(fut.result(timeout=10))
        except Exception:
            return False
        finally:
            ex.shutdown(wait=False)

    def _read(self, fd, rel, ex, from_card):
        """One chunk. With a stall time (the executor `ex`) a read that gives nothing for that long is given up: Unreadable('stalled'). An I/O error on a
        card that is still there is Unreadable too; a card that has gone is SourceLost (the job pauses and resumes when it is back)."""
        try:
            if ex is None:
                return self._read_raw(fd, rel)
            fut = ex.submit(self._read_raw, fd, rel)
            try:
                return fut.result(timeout=self.stall)
            except concurrent.futures.TimeoutError:
                self.hung = True
                if from_card and not self._source_alive():
                    raise SourceLost("the card stopped answering and is no longer mounted (%s)" % rel)
                raise Unreadable("stalled: no data for %d s" % int(self.stall))
        except OSError as e:
            if from_card and not self._source_alive():
                raise SourceLost("read error on %s: %s" % (rel, e.strerror or e))
            if e.errno in (errno.ENODEV, errno.ENXIO, errno.ENOENT) and not from_card:
                raise SourceLost("read error on %s: %s" % (rel, e.strerror or e))
            raise Unreadable("read error: %s" % (e.strerror or e))

    def _skip(self, rel, outs, why):
        """Skip a file ONCE: close its partial writes (left as NAME.partial, never deleted), record 'skipped' for every role, log it, let the device settle,
        and stop altogether after five in a row. The file is only read again by an explicit Retry."""
        for role, o in list(outs.items()):
            try:
                o[0].close()
            except OSError:
                pass
            self._fd(rel, role, "skipped", None, why)
        self.skipped[rel] = why
        db.event("skipped_unreadable", "%s: %s (skipped once, not retried)" % (rel, why), self.job_id)
        from . import audit
        audit.log("skipped_unreadable", job=self.job_id, rel=rel, why=why)
        log.warning("job %s: skipped %s: %s", self.job_id, rel, why)
        self.consec += 1
        if self.consec >= 5:
            raise Halted("halted: %d unreadable files in a row. The card is left alone (not read any further). Check the card and the reader, then press Retry." % self.consec)
        if self.settle and self.stop.wait(self.settle):
            raise Stopped()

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
                fd_ = os.open(final + ".partial", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o666)           # a symlink planted as the partial name is refused, never followed (a regular leftover is truncated as before)
                fh = os.fdopen(fd_, "wb")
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
            if from_card and self._source_alive():
                self._skip(rel, outs, "cannot open: %s" % (e.strerror or e))
                return
            for role, o in outs.items():
                o[0].close()
            raise SourceLost("cannot open %s: %s" % (src, e.strerror or e))
        _nocache(fd)
        tele = self.progress.tele
        sent = {}
        t_file = time.monotonic()
        uns, t_prev = {}, {}                                      # per destination: bytes written but not yet fsynced, and when the last sync (or the file) started
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="dit-read") if (self.stall and from_card) else None
        src_lim = self.settings.get("src_read_limit") if from_card else None
        got_src, unread, hung_here, eof = 0, None, False, False
        try:
            while True:
                if self.stop.is_set():
                    raise Stopped()
                t0 = time.monotonic()
                try:
                    buf = self._read(fd, rel, ex, from_card)
                except Unreadable as u:
                    unread = str(u); hung_here = self.hung and "stalled" in unread
                    break
                if not buf:
                    eof = True
                    break
                got_src += len(buf)
                if src_lim:                                       # a per-volume read limit on the card (the wait counts as the card's time)
                    lag = got_src / (float(src_lim) * 1e6) - (time.monotonic() - t_file)
                    if lag > 0:
                        time.sleep(lag)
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
                        uns[role] = uns.get(role, 0) + len(buf)
                        if uns[role] >= SYNC_CHUNK:                # bytes count as written to the disk only once fsync returns (live.Meter durable): a big file is synced in chunks, not at its end
                            t_s = time.monotonic()
                            os.fsync(outs[role][0].fileno())
                            t_e = time.monotonic()
                            tele.meter("w:" + role).add(0, t_e - t_s)
                            tele.meter("w:" + role).add_span(uns[role], t_prev.get(role, t_file), t_e)
                            uns[role], t_prev[role] = 0, t_e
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
            if ex is not None:
                ex.shutdown(wait=False)
            if not hung_here:
                os.close(fd)                                      # a stalled read still holds the descriptor: it is left open, never closed under a blocked read
        if unread:
            self._skip(rel, outs, unread)
            return
        if not eof:                                               # every destination was lost before the card was read to its end: the digest is only a prefix and must never be stored (audit H2)
            return
        self.consec = 0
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
                self.flusher.after_write(role, fh, tmp, sent.get(role, 0))     # per_file: F_FULLFSYNC now; batched: fsync now, drive flush before the read-back (dit/flush.py)
                fh.close()
                t_end = time.monotonic()
                tele.meter("w:" + role).add(0, t_end - t_sync)
                tele.meter("w:" + role).add_span(uns.get(role, 0), t_prev.get(role, t_file), t_end)      # the rest of this file is durable now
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
        self.progress.parts = 1 + len([r for r, d in self.dests.items() if not d.get("skip") and not d.get("cascade")]) + (1 if self.settings.get("source_verify", True) else 0)
        errs = []
        def commit(role, done):
            """batched flush: the renames of this group are made durable BEFORE the files are journaled 'verified' (a crash in between leaves them 'written': read back again on resume)."""
            if not done:
                return
            try:
                self.flusher.commit_renames(role, self.dests[role]["root"])
            except OSError as e:
                self._kill_role(role, "flush after rename failed: %s" % (e.strerror or e))
                del done[:]
                return
            for rel, final, got in done:
                self._finish_file(role, rel, final, got)
            del done[:]
        def one(role):
            done = []                                     # renamed, hash-checked, waiting for the rename flush (batched mode)
            try:
                one_(role, done)
            finally:
                commit(role, done)
        def one_(role, done):
            rows = db.q("SELECT d.rel, d.hash FROM job_file_dest d WHERE d.job_id=? AND d.role=? AND d.state IN ('written','copied') ORDER BY d.rel", (self.job_id, role))
            if self.flusher.mode == "batched" and rows:     # data first: nothing is read back (or renamed) before it is durable on this destination
                def _rb(rel):
                    p = os.path.join(self.full(role), rel)
                    return p + ".partial" if (os.path.exists(p + ".partial") or not os.path.exists(p)) else p
                try:
                    self.flusher.barrier(role, [_rb(r["rel"]) for r in rows], self.dests[role]["root"])
                except OSError as e:
                    self._kill_role(role, "flush before read-back failed: %s" % (e.strerror or e))
                    return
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
                                    meter=self.progress.tele.meter("v:" + role), limit=self.dests[role].get("read_limit_mbs") or self.dests[role].get("limit_mbs"))
                except Stopped:
                    return
                except FileNotFoundError:
                    if not os.path.lexists(final) and not os.path.lexists(final + ".partial"):
                        # journal says 'written' but the file never reached the disk (power loss before the directory entry was flushed): copy it again, the destination is fine
                        self._fd(r["rel"], role, "mismatch", None, "file missing at read-back (lost before it was flushed): copied again")
                        continue
                    self._fd(r["rel"], role, "failed", None, "read-back failed: No such file or directory")
                    self._kill_role(role, "read-back failed: No such file or directory")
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
                        if self.flusher.mode == "batched":
                            self.flusher.renamed(role, final)
                            done.append((r["rel"], final, got))
                            if len(done) >= flush.COMMIT_FILES:
                                commit(role, done)
                                if role in self.dead:
                                    return
                        else:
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
        if not self.settings.get("source_verify", True) or not self.source:
            return None
        if not os.path.isdir(self.source):
            self.source_note = "source check skipped: the card was removed before the final re-read"
            self.source_unreadable = True                          # the card was there when this run started and is gone now: not a plain "safe" (data-safety-03)
            return None
        self.progress.phase = "source check"
        bad = []
        try:
            for r in db.q("SELECT rel,src_hash FROM job_file WHERE job_id=? AND src_hash IS NOT NULL ORDER BY rel", (self.job_id,)):
                got = hash_file(os.path.join(self.source, r["rel"]), self.algo, lambda n: self.progress.add("src", n), self.stop,
                                meter=self.progress.tele.meter("vs"), limit=self.settings.get("src_read_limit"))
                if got != r["src_hash"]:
                    bad.append(r["rel"])
        except Stopped:
            raise
        except OSError:
            self.source_note = "source check skipped: the card was removed or unreadable"
            self.source_unreadable = True                          # the final re-read of the card errored: the job must not end as plain "safe" (audit L2)
            return None
        if bad:
            self.source_note = "source re-read differs from the copy hash for %d file(s): %s" % (len(bad), ", ".join(bad[:5]))
            return False
        return True

    def run(self):
        """Copy -> verify (-> retry bad files, max 2 rounds) -> source check; then the cascade roles (the Drive copy) from a VERIFIED copy, not the card.
        Raises SourceLost / Stopped / Blocked for the primary roles; a cascade role that fails is marked failed and never changes the primary result."""
        self.plan()
        casc = [r for r in self.dests if self.dests[r].get("cascade") and not self.dests[r].get("skip")]
        prim = [r for r in self.dests if r not in casc and not self.dests[r].get("skip")]
        src_ok = None
        if prim or not casc:
            self.only = set(prim) if casc else None
            self._rounds()
            src_ok = self.source_verify()
        if casc:
            self.cascade(casc)
        self.only = None
        return src_ok

    def _rounds(self):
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

    def cascade(self, casc):
        self.only = set(casc)
        self.prefer_copy = True
        others = [r for r in self.dests if r not in casc]
        have = others and db.one("SELECT 1 FROM job_file_dest WHERE job_id=? AND state='verified' AND role IN (%s)" % ",".join("?" * len(others)), [self.job_id] + others)
        if not have:
            for r in casc:
                self._kill_role(r, "no verified copy to cascade from")
            return
        db.event("cascade", "%s from a verified copy (not the card)" % ",".join(casc), self.job_id)
        try:
            self._rounds()
        except Stopped:
            raise
        except Exception as e:
            log.warning("cascade failed: %s", e)
            for r in casc:
                self._kill_role(r, "cascade stopped: %s" % e)

    # ---- results ---------------------------------------------------------
    def dest_summary(self, role):
        c = {r["state"]: r["n"] for r in db.q("SELECT state, COUNT(*) n FROM job_file_dest WHERE job_id=? AND role=? GROUP BY state", (self.job_id, role))}
        total = sum(c.values())
        skipped = c.get("skipped", 0)                 # unreadable on the card, skipped once: the rest still counts, the job says so (chain._settle)
        return {"total": total, "verified": c.get("verified", 0), "skipped": skipped, "states": c, "complete": total - skipped > 0 and c.get("verified", 0) == total - skipped}
