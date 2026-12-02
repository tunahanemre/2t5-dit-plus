"""2T5 SYNC+ service side: the private sync-only boot, the shell token gate, sessions, and adding files IN PLACE (spec 2026-11-09, sections 2, 4).

SYNC+ starts its own copy of this server with DIT_SYNC_ONLY=1. Everything here is fenced: no hub, no replication, no tailnet, only /api/sp/*. Files are registered where they are
(a pseudo job per folder and recording date, state `inplace`, `src_hash` = "inplace:<size>:<mtime_ns>"); the media is opened read-only and nothing is ever written beside it.
Lanes, track edits and Undo are in dit/synclanes.py; exports in dit/syncexport.py; the Dailies/RAW resolver in dit/syncmedia.py.
"""
from __future__ import annotations
import collections, hmac, json, logging, os, re, secrets, stat, subprocess, threading, time, urllib.parse
import concurrent.futures as cf
from . import config, db, meta, bwf, avsync, names, guard, clipmeta, syncmedia, tc as tcm

log = logging.getLogger("dit.syncplus")

PROTOCOL = "syncplus-1"
HEADER = "X-DIT-Standalone"
LOOP = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
VIDEO_EXT = {".braw", ".r3d", ".ari", ".arx", ".mxf", ".mov", ".mp4", ".m4v", ".mts", ".m2ts", ".avi", ".mkv", ".mpg", ".webm", ".360", ".insv", ".glv"}      # .360 GoPro MAX, .insv Insta360, .glv Garmin VIRB 360: MP4 files under another name
SOUND_EXT = {".wav", ".bwf", ".w64", ".aif", ".aiff", ".flac", ".mp3", ".m4a", ".aac", ".caf"}
MEDIA_EXT = VIDEO_EXT | SOUND_EXT
WAV_EXT = {".wav", ".bwf"}
SKIP_DIRS = {"__macosx", ".trashes", ".fseventsd", "system volume information", ".spotlight-v100", ".temporaryitems", ".documentrevisions-v100"}
MARKER = ".2t5-sync-plus-output"            # marker file of a folder SYNC+ made for exports: a later drop of its parent skips it
LIM = {"depth": 8, "files_per_drop": 3000, "entries_per_drop": 100000, "files_per_session": 20000, "wall_s": 60.0}


class Refused(Exception):
    """A plain-sentence refusal that answers 409 (or `code`)."""
    code = 409

    def __init__(self, msg, code=None):
        super().__init__(msg)
        if code:
            self.code = code


TOKEN = None
NONCE = None
_lock = threading.RLock()
BATCHES: dict = {}
_ADD = threading.Lock()                       # one add at a time (the walk and the probes are disk work)
PARENT_EXIT = lambda: os._exit(0)             # tests replace it


# ---------------------------------------------------------------------------------------------------------------- the SYNC+ folder
def folder():
    """The SYNC+ data folder (DIT_STANDALONE_DIR). Only this folder is ever written, besides an export folder the person chose."""
    d = os.environ.get("DIT_STANDALONE_DIR")
    if not d:
        raise RuntimeError("DIT_STANDALONE_DIR is not set")
    return d


def appdir(*a):
    return os.path.join(folder(), *a)


def _mk(p, mode=0o700):
    os.makedirs(p, exist_ok=True)
    try:
        os.chmod(p, mode)
    except OSError:
        pass
    return p


def _inside(path, root):
    try:
        p, r = os.path.realpath(path), os.path.realpath(root)
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def assert_fenced():
    """Boot assertion (review sec-3): every state path resolves INSIDE the SYNC+ folder, and the folder is not the Player's. Raises RuntimeError (the server then refuses to start)."""
    root = folder()
    player = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "2T5 DIT+")
    if os.path.realpath(root) == os.path.realpath(player):
        raise RuntimeError("the SYNC+ folder is the Player's folder")
    for name, p in (("DIT_DATA", config.DATA), ("DIT_STATE_DIR", config.STATE_DIR), ("the database", config.db_path()), ("the standalone folder", root)):
        if not _inside(p, root):
            raise RuntimeError("%s (%s) is outside the SYNC+ folder %s" % (name, p, root))
    if config.DATA_GUARD:
        raise RuntimeError("DIT_DATA_GUARD must not be set for SYNC+")
    if config.STANDALONE_APP:                       # 2T5 Sync+ (standalone): the full fence, and its own decoder folder
        from . import appfence
        appfence.fence(root, "Sync+")
        appfence.scope_decoders(root)


def _write_private(path, data):
    tmp = path + ".tmp-%d" % os.getpid()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)
    os.rename(tmp, path)      # same folder: replaces the target in one step; the 0600 mode of the temp file is kept (dit/atomicfile.py writes JSON with the default mode)


def start(port):
    """Server start: a fresh token + nonce, own token / port / pid files (never the Player's), the parent watcher. Returns the token."""
    global TOKEN, NONCE
    _mk(folder())
    TOKEN, NONCE = secrets.token_hex(32), secrets.token_hex(8)
    _write_private(appdir("sync-plus.token"), TOKEN)
    _write_private(appdir("sync-plus.port"), str(int(port)))
    _write_private(appdir("sync-plus.pid"), json.dumps({"pid": os.getpid(), "ppid": os.getppid(), "nonce": NONCE, "port": int(port), "protocol": PROTOCOL, "started": int(time.time())}))
    pp = os.environ.get("DIT_PARENT_PID")
    if pp and pp.isdigit():
        threading.Thread(target=_watch_parent, args=(int(pp), os.getppid()), daemon=True, name="sp-parent").start()
    return TOKEN


def cleanup():
    for n in ("sync-plus.token", "sync-plus.port", "sync-plus.pid"):
        try:
            os.unlink(appdir(n))
        except OSError:
            pass


def _watch_parent(pid, ppid0):
    """The child exits by itself when its parent dies (polled every 2 s): no orphan service survives a crashed shell."""
    while True:
        time.sleep(2.0)
        alive = True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            alive = False
        except PermissionError:
            pass
        if not alive or os.getppid() != ppid0:
            cleanup()
            PARENT_EXIT()
            return


def health():
    return {"sync_only": True, "protocol": PROTOCOL, "nonce": NONCE, "build": build_stamp(), "pid": os.getpid(), "ppid": os.getppid()}


def build_stamp():
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "BUILD")) as f:
            return f.read().strip()[:120]
    except OSError:
        return ""


def gate(h):
    """-> None when the caller may use /api/sp/*, else (code, body). Loopback + the per-launch token."""
    if getattr(h, "read_only", False):
        return 403, {"error": "SYNC+ works on this Mac's own address only"}
    ip = (getattr(h, "client_address", None) or ("",))[0]
    if ip not in LOOP:
        return 403, {"error": "SYNC+ works on this Mac's own address only"}
    got = h.headers.get(HEADER) or ""
    if not TOKEN or not hmac.compare_digest(got.encode("utf-8", "ignore"), TOKEN.encode()):
        return 401, {"error": "token required"}
    return None


# ---------------------------------------------------------------------------------------------------------------- the ffmpeg guard
def guard_argv(argv):
    """The ffmpeg / ffprobe protocol whitelist (review sec-5): every input named by path gets `-protocol_whitelist file` (so a playlist or a crafted container cannot make the tool
    open a network address); stdin inputs (`-i -`, pipe:) are left alone. Returns a new argv; anything that is not ffmpeg / ffprobe is returned as it was."""
    if not argv or not isinstance(argv, (list, tuple)):
        return argv
    exe = os.path.basename(str(argv[0]))
    if exe not in ("ffmpeg", "ffprobe") or "-protocol_whitelist" in argv:
        return argv
    a = list(argv)
    wl = ["-protocol_whitelist", "file"]
    if exe == "ffprobe":
        return [a[0]] + wl + a[1:]                                   # a global option for ffprobe
    out, i = [], 0
    while i < len(a):
        if a[i] == "-i" and i + 1 < len(a) and not (a[i + 1] == "-" or str(a[i + 1]).startswith("pipe:")):
            out += wl + ["-i", a[i + 1]]
            i += 2
            continue
        out.append(a[i])
        i += 1
    return out


_orig = {}


def install_guards():
    """Only in DIT_SYNC_ONLY mode: wrap subprocess so every ffmpeg / ffprobe call carries the whitelist. Idempotent."""
    if _orig:
        return
    _orig["run"], _orig["Popen"] = subprocess.run, subprocess.Popen
    run0, Popen0 = subprocess.run, subprocess.Popen

    def run(args, *a, **k):
        return run0(guard_argv(args), *a, **k)

    class Popen(Popen0):
        def __init__(self, args, *a, **k):
            super().__init__(guard_argv(args), *a, **k)
    subprocess.run, subprocess.Popen = run, Popen


# ---------------------------------------------------------------------------------------------------------------- schema
SCHEMA = """
CREATE TABLE IF NOT EXISTS sp_session(project_id INTEGER PRIMARY KEY, removed INTEGER NOT NULL DEFAULT 0, opened TEXT, mirror_ok TEXT);
CREATE TABLE IF NOT EXISTS sp_dailies(project_id INTEGER NOT NULL, job_id INTEGER NOT NULL, rel TEXT NOT NULL, path TEXT NOT NULL, size INTEGER, tc TEXT, dur_frames INTEGER, state TEXT NOT NULL DEFAULT 'attached', batch TEXT,
  PRIMARY KEY(project_id, job_id, rel));
CREATE TABLE IF NOT EXISTS sp_added(job_id INTEGER NOT NULL, rel TEXT NOT NULL, project_id INTEGER NOT NULL, batch TEXT NOT NULL, added_at TEXT NOT NULL, removed_at TEXT, PRIMARY KEY(job_id, rel));
CREATE INDEX IF NOT EXISTS ix_sp_added_batch ON sp_added(batch);
CREATE TABLE IF NOT EXISTS sp_log(id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL, ts TEXT NOT NULL, action TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sp_track_auto(project_id INTEGER NOT NULL, key TEXT NOT NULL, label TEXT NOT NULL, PRIMARY KEY(project_id, key));
"""


def init_schema():
    c = db.conn()
    c.executescript(SCHEMA)
    if "batch" not in {r[1] for r in c.execute("PRAGMA table_info(sp_dailies)")}:
        c.execute("ALTER TABLE sp_dailies ADD COLUMN batch TEXT")
    c.commit()


# ---------------------------------------------------------------------------------------------------------------- undo of "add files": a SOFT hide
def set_batch_hidden(pid, batch, hidden):
    """Hide (removed_at set) or restore (removed_at cleared) every file one add brought in. Rows are never deleted and no media is touched; the lanes, the sync and the exports simply do not see
    a hidden file. -> number of files."""
    ts = db.now() if hidden else None
    with db._wlock:
        rows = db.q("SELECT job_id, rel FROM sp_added WHERE project_id=? AND batch=?", (int(pid), batch))
        if hidden:
            db.run("UPDATE sp_added SET removed_at=? WHERE project_id=? AND batch=? AND removed_at IS NULL", (ts, int(pid), batch))
        else:
            db.run("UPDATE sp_added SET removed_at=NULL WHERE project_id=? AND batch=?", (int(pid), batch))
        db.run("UPDATE sp_dailies SET state=? WHERE project_id=? AND batch=?", ("hidden" if hidden else "attached", int(pid), batch))
    avsync.kick()
    return len(rows)


def added_batches(pid):
    return [dict(r) for r in db.q("SELECT batch, COUNT(*) n, MIN(added_at) added_at, SUM(removed_at IS NOT NULL) hidden FROM sp_added WHERE project_id=? GROUP BY batch ORDER BY MIN(added_at) DESC", (int(pid),))]


# ---------------------------------------------------------------------------------------------------------------- sessions
def _session_row(pid):
    r = db.one("SELECT p.id, p.name, p.created, COALESCE(s.removed,0) removed, s.opened FROM project p LEFT JOIN sp_session s ON s.project_id=p.id WHERE p.id=?", (int(pid),))
    if not r:
        raise Refused("No such session (id %r)" % (pid,), 404)
    return r


def counts(pid):
    v = s = 0
    for c in avsync.load_clips(pid):
        if c["kind"] == "video":
            v += 1
        else:
            s += 1
    return {"video": v, "sound": s, "clips": v + s}


def sessions(include_removed=False):
    out = []
    for r in db.q("SELECT p.id, p.name, p.created, COALESCE(s.removed,0) removed, s.opened FROM project p LEFT JOIN sp_session s ON s.project_id=p.id ORDER BY COALESCE(s.opened, p.created) DESC, p.id DESC"):
        if r["removed"] and not include_removed:
            continue
        out.append({"id": r["id"], "name": r["name"], "removed": bool(r["removed"]), "updated": r["opened"] or r["created"], **counts(r["id"])})
    last = db.get_setting("sp_last_session")
    if last is not None and not any(s["id"] == last for s in out):
        last = None
    return {"sessions": out[:10] if not include_removed else out, "last": last}


def _clean_name(name):
    n = re.sub(r"\s+", " ", "".join(c for c in str(name or "") if c.isprintable())).strip()
    if not n or len(n) > 80:
        raise ValueError("Give the session a name of at most 80 characters")
    return n


def new_session(name):
    n = _clean_name(name)
    base, k = n, 1
    while db.one("SELECT 1 FROM project WHERE name=?", (n,)):
        k += 1
        n = "%s %d" % (base, k)
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", (n, "SYNC+", db.now()))
    db.run("INSERT OR REPLACE INTO sp_session(project_id,removed,opened) VALUES(?,0,?)", (pid, db.now()))
    db.set_setting("sp_last_session", pid)
    from . import synclanes
    synclanes.init_session(pid)                       # one camera track and one sound track
    return {"id": pid, "name": n}


def rename_session(pid, name):
    _session_row(pid)
    n = _clean_name(name)
    other = db.one("SELECT id FROM project WHERE name=? AND id<>?", (n, int(pid)))
    if other:
        raise Refused("There is already a session called %s" % n, 409)
    db.run("UPDATE project SET name=? WHERE id=?", (n, int(pid)))
    return {"ok": True, "name": n}


def set_removed(pid, removed):
    _session_row(pid)
    db.run("INSERT INTO sp_session(project_id,removed,opened) VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET removed=excluded.removed", (int(pid), 1 if removed else 0, db.now()))
    return {"ok": True, "message": "Removed from SYNC+ only. Your files are not touched." if removed else "Session restored."}


def open_session(pid):
    r = _session_row(pid)
    if r["removed"]:
        raise Refused("That session was removed. Restore it first.", 409)
    db.run("INSERT INTO sp_session(project_id,removed,opened) VALUES(?,0,?) ON CONFLICT(project_id) DO UPDATE SET opened=excluded.opened", (int(pid), db.now()))
    db.set_setting("sp_last_session", int(pid))
    return {"ok": True, "session": r["id"], "name": r["name"]}


def need_session(v):
    try:
        pid = int(v)
    except (TypeError, ValueError):
        raise ValueError("session is a number")
    r = _session_row(pid)
    if r["removed"]:
        raise Refused("That session was removed. Restore it first.", 409)
    return pid


# ---------------------------------------------------------------------------------------------------------------- refusing roots
def _components(p):
    return [x for x in os.path.normpath(p).split(os.sep) if x]


def off_limits(path):
    """-> the volume name when this path is on an off-limits drive (config.OFF_LIMITS_VOLUMES, from DIT_OFF_LIMITS_VOLUMES: empty on a stranger's Mac), else None. Decided from the TEXT of the
    path first: the drive is never touched to find out."""
    comps = _components(path)
    vols = [c.lower() for c in _components(config.VOLUMES)]
    if [c.lower() for c in comps[:len(vols)]] == vols and len(comps) > len(vols) and comps[len(vols)].lower() in config.OFF_LIMITS_VOLUMES:
        return comps[len(vols)]
    return None


def refuse_root(path):
    """-> None, or the plain sentence why this dropped path is not accepted."""
    p = os.path.abspath(os.path.expanduser(str(path)))
    if "\0" in p:
        return "That path cannot be read."
    v = off_limits(p)
    if v:
        return "%s is off limits and cannot be added." % v
    home = os.path.expanduser("~")
    if os.path.normpath(p) in ("/", os.path.normpath(config.VOLUMES), "/Volumes", os.path.normpath(home)):
        return "Choose a folder with media in it, not a whole drive."
    real = os.path.realpath(p)
    v = off_limits(real)
    if v:
        return "%s is off limits and cannot be added." % v
    if os.path.normpath(real) in ("/", os.path.normpath(config.VOLUMES), os.path.realpath("/Volumes"), os.path.realpath(home)):
        return "Choose a folder with media in it, not a whole drive."
    return None


def on_drive_mirror(path):
    p = os.path.realpath(path)
    return config.on_google_drive(p)


# ---------------------------------------------------------------------------------------------------------------- the walk
def _is_media(name):
    return os.path.splitext(name)[1].lower() in MEDIA_EXT


def walk_root(root, dev, deadline, budget):
    """Walk one root: -> (files [(rel, size, mtime_ns)], skipped [(name, reason)], stop_note|None). Depth, entry, file and time limits; symlinks are not followed; one device."""
    files, skipped = [], []
    stack = [(root, 0)]
    entries = 0
    stop = None
    while stack:
        d, depth = stack.pop()
        try:
            it = list(os.scandir(d))
        except OSError as e:
            skipped.append((os.path.basename(d) or d, "cannot be read: %s" % (e.strerror or "no access")))
            continue
        it.sort(key=lambda e: e.name)
        for e in it:
            entries += 1
            if time.time() > deadline:
                return files, skipped, "The walk stopped after %d seconds; add the rest in another drop." % LIM["wall_s"]
            if entries > LIM["entries_per_drop"]:
                return files, skipped, "The walk stopped after %d entries; add the rest in another drop." % LIM["entries_per_drop"]
            name = e.name
            low = name.lower()
            if name.startswith("._") or name == ".DS_Store":
                continue
            try:
                lst = e.stat(follow_symlinks=False)
            except OSError as ex:
                skipped.append((name, "cannot be read: %s" % (ex.strerror or "no access")))
                continue
            if stat.S_ISLNK(lst.st_mode):
                tgt = os.path.realpath(e.path)
                skipped.append((name, "already in this session" if _inside(tgt, root) else "the link points outside the folder"))
                continue
            if stat.S_ISDIR(lst.st_mode):
                if name.startswith(".") or low in SKIP_DIRS or low.endswith(".app") or lst.st_dev != dev:
                    continue
                if os.path.exists(os.path.join(e.path, MARKER)):
                    continue                                          # SYNC+'s own export folder
                if depth + 1 > LIM["depth"]:
                    skipped.append((name, "cannot be read: too deep"))
                    continue
                stack.append((e.path, depth + 1))
                continue
            if not stat.S_ISREG(lst.st_mode):
                skipped.append((name, "not a media file"))           # FIFO, device, socket: never opened
                continue
            if name.startswith("."):
                continue
            if not _is_media(name):
                skipped.append((name, "not a media file"))
                continue
            if lst.st_dev != dev:
                continue
            if len(files) >= budget:
                return files, skipped, "Only %d media files are read from one drop; add the rest in another drop." % budget
            files.append((os.path.relpath(e.path, root), lst.st_size, lst.st_mtime_ns))
    return files, skipped, stop


def explicit_file(root, path):
    """One dropped FILE (not a folder walk): -> ((rel,size,mtime_ns) | None, skip reason | None)."""
    try:
        lst = os.lstat(path)
    except OSError as e:
        return None, "cannot be read: %s" % (e.strerror or "no access")
    name = os.path.basename(path)
    if name.startswith("._") or name == ".DS_Store":
        return None, None
    if stat.S_ISLNK(lst.st_mode):
        return None, "already in this session" if _inside(os.path.realpath(path), root) else "the link points outside the folder"
    if not stat.S_ISREG(lst.st_mode):
        return None, "not a media file"
    if not _is_media(name):
        return None, "not a media file"
    return (os.path.relpath(os.path.join(root, name), root), lst.st_size, lst.st_mtime_ns), None


# ---------------------------------------------------------------------------------------------------------------- quick facts (date, duration, timecode) before registering
def quick(path):
    """{date 'YYYY-MM-DD'|None, dur, tc, ok, why}. A cheap look: a WAV header, or ONE ffprobe call. Used to split a drop into recording days and to spot the same file on two drives."""
    ext = os.path.splitext(path)[1].lower()
    out = {"date": None, "dur": None, "tc": None, "ok": True, "why": ""}
    if ext in WAV_EXT:
        i = bwf.read(path)
        if not i.get("ok"):
            out.update(ok=False, why=i.get("error") or "not a WAVE file")
            return out
        bx = i.get("bext") or {}
        out.update(date=bx.get("date") or None, dur=i.get("duration"), tc=i.get("start_seconds"))
        return out
    ff = meta.tool("ffprobe")
    if not ff:
        out.update(ok=False, why="the media reader is not installed")
        return out
    raw, why = meta.ffprobe_json(path)                                   # the same ffprobe run the clip record reads next (one header read, not two)
    if raw is None:
        out.update(ok=False, why=(why or "unreadable")[:160])
        return out
    try:
        d = json.loads(raw.decode() or "{}")
    except ValueError:
        out.update(ok=False, why="unreadable")
        return out
    fmt = d.get("format") or {}
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    for s in d.get("streams") or []:
        for k, v in (s.get("tags") or {}).items():
            tags.setdefault(k.lower(), v)
    dt = avsync._local_dt(tags.get("creation_time"))
    out.update(date=dt.date().isoformat() if dt else None, dur=float(fmt["duration"]) if fmt.get("duration") else None, tc=tags.get("timecode"))
    if not (d.get("streams") or []):
        out.update(ok=False, why="no picture or sound in that file")
    return out


# ---------------------------------------------------------------------------------------------------------------- batches
class Batch:
    def __init__(self, session, paths, target):
        self.id = "b" + secrets.token_hex(6)
        self.session, self.paths, self.target = session, paths, target
        self.devices = None                                   # the camera names a dropped folder's tracks are made for, in order (the page's ghost rows)
        self.after_track = self.pos = None                    # a dropped folder makes its track under this track id / at this index
        self.state, self.read, self.of = "reading", 0, 0
        self.added = {"video": 0, "sound": 0}
        self.skipped: list = []
        self.warnings: list = []
        self.message = "Reading"
        self.finished = False
        self.keys: list = []
        self.error = None

    def doc(self):
        return {"id": self.id, "state": self.state, "read": self.read, "of": self.of, "added": dict(self.added), "skipped": [{"name": n, "reason": r} for n, r in self.skipped[:200]],
                "skipped_n": len(self.skipped), "message": self.message, "warnings": list(self.warnings), "finished": self.finished, **({"error": self.error} if self.error else {})}


def batch_doc(bid):
    b = BATCHES.get(bid)
    if not b:
        raise Refused("No such batch", 404)
    return b.doc()


def _end_message(b):
    v, s = b.added["video"], b.added["sound"]
    if not v and not s:
        return "Nothing was added." + (" %d skipped." % len(b.skipped) if b.skipped else "")
    return "Added %d video and %d sound files." % (v, s) + (" %d skipped." % len(b.skipped) if b.skipped else "")


def add(session, paths, target="auto", confirm_mirror=False, after_track=None, pos=None, devices=None):
    """Start adding dropped paths. -> {batch} at once, or {needs_confirm} (a Google Drive folder, asked once per session). A refused root raises Refused."""
    pid = need_session(session)
    if not isinstance(paths, list) or not paths or len(paths) > 5000:
        raise ValueError("paths must be a list of 1 to 5000 paths")
    real = []
    for p in paths:
        if not isinstance(p, str) or not p:
            raise ValueError("a path must be text")
        why = refuse_root(p)
        if why:
            raise Refused(why)
        real.append(os.path.realpath(os.path.expanduser(p)))
    row = db.one("SELECT mirror_ok FROM sp_session WHERE project_id=?", (pid,)) or {}
    ok_roots = set(json.loads(row.get("mirror_ok") or "[]"))
    mirror = [r for r in real if on_drive_mirror(r)]
    if mirror and not confirm_mirror and not all(m in ok_roots for m in mirror):
        return {"needs_confirm": "drive_mirror", "root": mirror[0], "message": "This folder is on Google Drive. Reading it may download its files first. Read it anyway?"}
    if mirror:
        db.run("INSERT INTO sp_session(project_id,removed,opened,mirror_ok) VALUES(?,0,?,?) ON CONFLICT(project_id) DO UPDATE SET mirror_ok=excluded.mirror_ok",
               (pid, db.now(), json.dumps(sorted(ok_roots | set(mirror)))))
    b = Batch(pid, real, target)
    b.after_track = after_track if isinstance(after_track, str) and "|" in after_track else None
    b.pos = int(pos) if isinstance(pos, int) and not isinstance(pos, bool) and pos >= 0 else None
    b.devices = [" ".join(d.split())[:32] for d in devices if isinstance(d, str) and d.strip()][:32] if isinstance(devices, list) else None
    with _lock:
        BATCHES[b.id] = b
        for old in [k for k, v in BATCHES.items() if v.finished and k != b.id][:-20]:
            BATCHES.pop(old, None)
    threading.Thread(target=_run_batch, args=(b,), daemon=True, name="sp-add-" + b.id).start()
    return {"batch": b.id}


def _known_paths(pid):
    """realpath set of every file already in the session, and (name,size)->[(dur, tc, drive)] for the same-file-on-another-drive check."""
    paths, by = set(), collections.defaultdict(list)
    for r in db.q("SELECT d.root, f.rel, f.size, c.meta_json FROM job j JOIN job_dest d ON d.job_id=j.id AND d.role='A' JOIN job_file f ON f.job_id=j.id LEFT JOIN clip c ON c.job_id=f.job_id AND c.rel=f.rel "
                  "WHERE j.project_id=? AND NOT EXISTS (SELECT 1 FROM sp_added a WHERE a.job_id=f.job_id AND a.rel=f.rel AND a.removed_at IS NOT NULL)", (pid,)):
        paths.add(os.path.join(r["root"], r["rel"]))
        try:
            t = (json.loads(r["meta_json"] or "{}").get("technical") or {})
        except ValueError:
            t = {}
        by[(os.path.basename(r["rel"]), r["size"])].append((t.get("duration"), t.get("timecode"), _drive_of(r["root"])))
    return paths, by


def _drive_of(path):
    comps = _components(path)
    vols = _components(config.VOLUMES)
    if comps[:len(vols)] == vols and len(comps) > len(vols):
        return comps[len(vols)]
    return "this Mac"


def _run_batch(b):
    with _ADD:
        try:
            _do_batch(b)
        except Refused as e:
            b.error, b.state, b.message = str(e), "error", str(e)
        except Exception as e:
            log.exception("add")
            b.error, b.state, b.message = "Adding failed: %s" % type(e).__name__, "error", "Adding failed: %s" % type(e).__name__
        b.finished = True
        if b.state != "error":
            b.state = "done"
            b.message = _end_message(b)
        avsync.kick()                                          # the worker may have deferred the waveform work while this add was reading: wake it now that the whole pool is in


def _do_batch(b):
    pid = b.session
    deadline = time.time() + LIM["wall_s"]
    known, by_name = _known_paths(pid)
    n_session = db.one("SELECT COUNT(*) n FROM job_file f JOIN job j ON j.id=f.job_id WHERE j.project_id=?", (pid,))["n"]
    units = collections.OrderedDict()                        # root -> [(rel, size, mtime_ns)]
    drop_files = 0
    for p in b.paths:
        try:
            st = os.lstat(p)
        except OSError as e:
            b.skipped.append((os.path.basename(p), "cannot be read: %s" % (e.strerror or "no access")))
            continue
        if stat.S_ISDIR(st.st_mode):
            budget = max(0, LIM["files_per_drop"] - drop_files)
            fl, sk, note = walk_root(p, st.st_dev, deadline, budget)
            units.setdefault(p, []).extend(fl)
            drop_files += len(fl)
            b.skipped += sk
            if note:
                b.warnings.append(note)
        else:
            root = os.path.dirname(p)
            f, why = explicit_file(root, p)
            if f:
                units.setdefault(root, []).append(f)
                drop_files += 1
            elif why:
                b.skipped.append((os.path.basename(p), why))
    # session cap, duplicates (same real path)
    todo = []
    for root, fl in units.items():
        for rel, size, mt in fl:
            ap = os.path.join(root, rel)
            if ap in known:
                b.skipped.append((os.path.basename(rel), "already in this session"))
                continue
            known.add(ap)
            todo.append((root, rel, size, mt))
    if n_session + len(todo) > LIM["files_per_session"]:
        room = max(0, LIM["files_per_session"] - n_session)
        b.warnings.append("A session holds up to %d media files; %d were not added." % (LIM["files_per_session"], len(todo) - room))
        todo = todo[:room]
    b.of = len(todo)
    b.message = "Reading %d of %d files" % (0, b.of)
    # quick facts, a few at a time (each probe has its own timeout)
    facts = {}

    def q1(item):
        root, rel, size, mt = item
        try:
            return item, quick(os.path.join(root, rel))
        except Exception as e:
            return item, {"date": None, "dur": None, "tc": None, "ok": False, "why": type(e).__name__}
    with cf.ThreadPoolExecutor(4) as ex:
        for item, f in ex.map(q1, todo):
            b.read += 1
            b.message = "Reading %d of %d files" % (b.read, b.of)
            facts[(item[0], item[1])] = f
    groups = collections.OrderedDict()                       # (root, date) -> [item]
    originals = _originals(pid)
    n_dail = 0
    for item in todo:
        root, rel, size, mt = item
        f = facts[(root, rel)]
        if not f["ok"]:
            b.skipped.append((os.path.basename(rel), "cannot be read: %s" % f["why"]))
            continue
        if os.path.splitext(rel)[1].lower() in VIDEO_EXT:                                    # a dropped file that is the DAILIES of a clip already here is attached to it, not added as a clip
            hit, why = _dailies_match(originals, item, f)
            if hit:
                db.run("INSERT OR REPLACE INTO sp_dailies(project_id,job_id,rel,path,size,tc,dur_frames,state,batch) VALUES(?,?,?,?,?,?,?,'attached',?)",
                       (pid, hit["job_id"], hit["rel"], os.path.join(root, rel), size, f["tc"], int(round((f["dur"] or 0) * hit["fps"])), b.id))
                n_dail += 1
                continue
            if why:
                b.warnings.append(why)
        same = [x for x in by_name.get((os.path.basename(rel), size), []) if _same_media(x, f) and x[2] != _drive_of(root)]
        if same:
            b.skipped.append((os.path.basename(rel), "same as %s on %s" % (os.path.basename(rel), same[0][2])))
            continue
        by_name[(os.path.basename(rel), size)].append((f["dur"], f["tc"], _drive_of(root)))
        date = f["date"] or time.strftime("%Y-%m-%d", time.localtime(mt / 1e9))
        groups.setdefault((root, date if (f["date"] or mt) else "Undated"), []).append(item)
    # A camera's own WAV (GoPro RAW audio: the same name as its picture, in the same folder) belongs to its picture: it is registered in the SAME job, whatever day its own date says
    # (a WAV carries no date of its own, so it would otherwise fall on its file's modified day, and a picture recorded late in the evening UTC is a day apart). avsync pairs them by (job, folder, name).
    pic_group = {}
    for gk, its in groups.items():
        for it in its:
            if os.path.splitext(it[1])[1].lower() in VIDEO_EXT:
                pic_group[(it[0],) + avsync._stem_key({"rel": it[1], "job_id": 0})[1:]] = gk
    for gk in list(groups):
        for it in list(groups[gk]):
            if os.path.splitext(it[1])[1].lower() in VIDEO_EXT:
                continue
            tgt = pic_group.get((it[0],) + avsync._stem_key({"rel": it[1], "job_id": 0})[1:])
            if tgt is not None and tgt != gk:
                groups[gk].remove(it)
                groups[tgt].append(it)
        if not groups[gk]:
            del groups[gk]
    if n_dail:
        b.warnings.append("Matched %d file%s as dailies of existing clips." % (n_dail, "" if n_dail == 1 else "s"))
    b.state = "matching"
    jobs = []
    for (root, date), items in sorted(groups.items(), key=lambda kv: (kv[0][1], kv[0][0])):          # days are numbered in date order
        jobs.append((_register(pid, root, date, items, b.id), root))
    for jid, root in jobs:
        _build(jid, root)
    for jid, root in jobs:
        for r in db.q("SELECT rel FROM job_file WHERE job_id=?", (jid,)):
            c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, r["rel"]))
            if not c:
                b.skipped.append((os.path.basename(r["rel"]), "cannot be read: not recognized as video or sound"))
                continue
            kind = avsync.kind_of(json.loads(c["meta_json"] or "{}"))
            if kind in ("video", "sound"):
                b.added[kind] += 1
                b.keys.append({"job_id": jid, "rel": r["rel"], "kind": kind})
            else:
                b.skipped.append((os.path.basename(r["rel"]), "not a media file"))
    from . import synclanes
    inv_ops, red_ops = synclanes.after_add(pid, b)
    if jobs or n_dail:                                                # Undo / Redo of "add files": a soft hide of this batch's rows (never a delete)
        synclanes._log(pid, "add files", [{"op": "added", "batch": b.id, "hidden": True}] + inv_ops, [{"op": "added", "batch": b.id, "hidden": False}] + red_ops)      # the placements, new tracks and renames of a folder drop are part of the SAME undo step
    avsync.kick()


def _originals(pid):
    out = []
    for c in avsync.load_clips(pid):
        if c["kind"] != "video":
            continue
        t = c["m"].get("technical") or {}
        out.append({"job_id": c["job_id"], "rel": c["rel"], "stem": syncmedia.stem(c["rel"]), "tc": t.get("timecode"), "dur": t.get("duration"), "fps": float(t.get("fps") or 25), "name": c["name"]})
    return out


def _dailies_match(originals, item, f):
    """-> (original | None, warning | None). Same name stem, the same start timecode and a length within one frame = the dailies of that clip. A different timecode is NOT attached."""
    st = syncmedia.stem(item[1])
    cands = [o for o in originals if o["stem"] == st and o["dur"] is not None and f["dur"] is not None and abs(float(o["dur"]) - float(f["dur"])) <= 1.0 / o["fps"] + 1e-6]
    for o in cands:
        if o["tc"] and f["tc"] and str(o["tc"]) == str(f["tc"]):
            return o, None
    if cands and cands[0]["tc"] and f["tc"]:
        o = cands[0]
        return None, "Not used as dailies of %s: its timecode is %s, the original's is %s." % (os.path.splitext(o["name"])[0], f["tc"], o["tc"])
    return None, None


def _same_media(x, f):
    dur, tc, _ = x
    if (dur is None) != (f["dur"] is None) or (dur is not None and abs(float(dur) - float(f["dur"])) > 0.05):
        return False
    return str(tc) == str(f["tc"]) or (isinstance(tc, (int, float)) and isinstance(f["tc"], (int, float)) and abs(tc - f["tc"]) < 0.001)


def _day_id(pid, date):
    r = db.one("SELECT id FROM shoot_day WHERE project_id=? AND date=?", (pid, date))
    if r:
        return r["id"]
    n = (db.one("SELECT COALESCE(MAX(n),0) m FROM shoot_day WHERE project_id=?", (pid,))["m"] or 0) + 1
    return db.run("INSERT INTO shoot_day(project_id,n,date,label) VALUES(?,?,?,?)", (pid, n, date, "Undated" if date == "Undated" else ""))


def _register(pid, root, date, items, batch_id=""):
    """One pseudo job for (root, recording date): state `inplace`, one job_dest (role A, the root's realpath) and one job_file per file. Nothing is counted as a copy anywhere."""
    day = _day_id(pid, date)
    name = os.path.basename(root) or root
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,roll,algo,total_files,total_bytes,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, day, "inplace", db.now(), name, name, name, "xxh64", len(items), sum(i[2] for i in items), root))
    db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?)", (jid, "A", root, "complete", "", 0))
    for _root, rel, size, mt in items:
        db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, rel, size, "inplace:%d:%d" % (size, mt), "inplace", mt))
        db.run("INSERT OR IGNORE INTO sp_added(job_id,rel,project_id,batch,added_at) VALUES(?,?,?,?,?)", (jid, rel, pid, batch_id, db.now()))
    return jid


def _build(jid, root):
    clipmeta.build(jid, root)
    from . import synclanes
    synclanes.label_cameras(jid)


# ---------------------------------------------------------------------------------------------------------------- refresh / re-stat
def inplace_token(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return "inplace:%d:%d" % (st.st_size, st.st_mtime_ns)


def changed_files(pid):
    """-> [(job_id, rel)] whose size or mtime differs from what was registered (the file was replaced after it was added)."""
    out = []
    for r in db.q("SELECT j.id jid, d.root, f.rel, f.src_hash FROM job j JOIN job_dest d ON d.job_id=j.id AND d.role='A' JOIN job_file f ON f.job_id=j.id WHERE j.project_id=? AND j.state='inplace'", (pid,)):
        tok = inplace_token(os.path.join(r["root"], r["rel"]))
        if tok is not None and tok != r["src_hash"]:
            out.append((r["jid"], r["rel"]))
    return out


def refresh(session):
    """`Refresh changed files`: re-stat every file, re-read the changed ones and let the matching run again."""
    pid = need_session(session)
    b = Batch(pid, [], "auto")
    with _lock:
        BATCHES[b.id] = b
    changed = changed_files(pid)

    def go():
        with _ADD:
            try:
                by_job = collections.defaultdict(list)
                for jid, rel in changed:
                    by_job[jid].append(rel)
                b.of = len(changed)
                for jid, rels in by_job.items():
                    root = db.one("SELECT root FROM job_dest WHERE job_id=? AND role='A'", (jid,))["root"]
                    for rel in rels:
                        st = os.stat(os.path.join(root, rel))
                        db.run("UPDATE job_file SET size=?, mtime_ns=?, src_hash=? WHERE job_id=? AND rel=?", (st.st_size, st.st_mtime_ns, "inplace:%d:%d" % (st.st_size, st.st_mtime_ns), jid, rel))
                        b.read += 1
                    _build(jid, root)
                avsync.kick()
                b.message = "Re-read %d changed file%s." % (len(changed), "" if len(changed) == 1 else "s") if changed else "No file has changed."
            except Exception as e:
                log.exception("refresh")
                b.error, b.state, b.message = "Refresh failed: %s" % type(e).__name__, "error", "Refresh failed: %s" % type(e).__name__
            b.finished = True
            avsync.kick()
            if b.state != "error":
                b.state = "done"
    threading.Thread(target=go, daemon=True, name="sp-refresh").start()
    return {"batch": b.id}


# ---------------------------------------------------------------------------------------------------------------- the minimal hub the sync worker needs
class StubHub:
    live = True
    vols: dict = {}

    @property
    def running(self):
        """Truthy while an add or a refresh is still reading files: the sync worker then holds the waveform work (the sweep defers it) instead of matching the first clips against a pool that
        has only some of the files in it (the clips of the first folder were matched against an empty pool, and the first waveform pass ran while the rest was still registering)."""
        return {b.id: True for b in list(BATCHES.values()) if not b.finished}


def start_worker():
    """The sound/video and camera/camera sweeps (dit/avsync.py Worker) on a stub hub: no volume watcher, no offload, no replication."""
    hub = StubHub()
    w = avsync.Worker(hub)
    w.start()
    return w


# ---------------------------------------------------------------------------------------------------------------- settings
THEMES = ("system", "light", "dark")
SETTING_KEYS = ("export_folder", "media_mode", "multicam", "theme")


def settings_get():
    return {"export_folder": db.get_setting("export_folder", "") or "", "media_mode": db.get_setting("media_mode", "raw"), "multicam": "auto" if db.get_setting("sync_multicam", True) else "off",
            "theme": db.get_setting("sp_theme", "system"), "data_dir": folder()}


def settings_set(body):
    unknown = sorted(k for k in body if k not in SETTING_KEYS and k != "session")
    if unknown:
        raise ValueError("no such setting: %s" % ", ".join(unknown))            # never 'saved' for a name that saves nothing
    if "theme" in body:                                                         # kept in the service's own database, not the page: the port (so the origin) changes at every launch
        if body["theme"] not in THEMES:
            raise ValueError("theme is system, light or dark")
        db.set_setting("sp_theme", body["theme"])
    if "media_mode" in body:
        if body["media_mode"] not in ("raw", "dailies"):
            raise ValueError("media_mode is raw or dailies")
        db.set_setting("media_mode", body["media_mode"])
    if "multicam" in body:
        if body["multicam"] not in ("auto", "off"):
            raise ValueError("multicam is auto or off")
        db.set_setting("sync_multicam", body["multicam"] == "auto")
    if "export_folder" in body and not body["export_folder"]:
        db.set_setting("export_folder", "")                                       # back to the default folder (the readers treat "" as unset)
    elif body.get("export_folder"):
        from . import syncexport
        why = syncexport.folder_check(None, body["export_folder"])
        if why:
            raise ValueError(why)
        db.set_setting("export_folder", os.path.realpath(body["export_folder"]))
    return settings_get()
