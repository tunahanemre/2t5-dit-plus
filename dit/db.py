"""SQLite state: one file on the internal disk, WAL, one connection per thread, serialised writes."""
from __future__ import annotations
import json, os, re, sqlite3, threading, time
from . import config, node

SCHEMA = """
CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS project(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, client TEXT, descr TEXT, created TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open', daily_gb REAL NOT NULL DEFAULT 200, notes TEXT);
CREATE TABLE IF NOT EXISTS shoot_day(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), n INTEGER NOT NULL, date TEXT NOT NULL,
  label TEXT, status TEXT NOT NULL DEFAULT 'open', closed TEXT, UNIQUE(project_id,n));
CREATE TABLE IF NOT EXISTS camera(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), label TEXT NOT NULL,
  brand TEXT, model TEXT, body_serial TEXT, body_match_ok INTEGER NOT NULL DEFAULT 0,
  gear_uid TEXT, operator TEXT, formats TEXT, colour TEXT, notes TEXT, UNIQUE(project_id,label));
CREATE TABLE IF NOT EXISTS camera_lens(camera_id INTEGER NOT NULL REFERENCES camera(id), gear_uid TEXT NOT NULL, PRIMARY KEY(camera_id,gear_uid));
CREATE TABLE IF NOT EXISTS gear(
  uid TEXT PRIMARY KEY, code TEXT, category TEXT, grp TEXT, name TEXT NOT NULL, brand TEXT, model TEXT, serial TEXT,
  status TEXT, location TEXT, lend_json TEXT, specs_json TEXT, ids_json TEXT, assets_updated TEXT,
  origin TEXT NOT NULL DEFAULT 'assets', sync_state TEXT NOT NULL DEFAULT 'synced', sync_note TEXT, fetched TEXT);
CREATE INDEX IF NOT EXISTS ix_gear_grp ON gear(grp);
CREATE TABLE IF NOT EXISTS card(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), camera_id INTEGER REFERENCES camera(id),
  operator TEXT, card_label TEXT NOT NULL, brand TEXT, model TEXT, serial TEXT, capacity INTEGER,
  volume_uuid TEXT, volume_name TEXT, id_token TEXT, gear_uid TEXT, next_roll INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drive(
  id INTEGER PRIMARY KEY, name TEXT, hw_serial TEXT, volume_uuid TEXT, capacity INTEGER, sentinel_id TEXT,
  first_seen TEXT NOT NULL, last_seen TEXT);
CREATE TABLE IF NOT EXISTS drive_choice(
  drive_key TEXT PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('card','target','ignore','off_limits')), name TEXT, serial TEXT, volume_uuid TEXT, size INTEGER, fs TEXT, family TEXT,
  source TEXT NOT NULL DEFAULT 'user', chosen_at TEXT NOT NULL, last_seen TEXT);
CREATE INDEX IF NOT EXISTS ix_drive_choice_uuid ON drive_choice(volume_uuid);
CREATE INDEX IF NOT EXISTS ix_drive_choice_serial ON drive_choice(serial);
CREATE TABLE IF NOT EXISTS drive_assign(
  drive_id INTEGER NOT NULL REFERENCES drive(id), project_id INTEGER NOT NULL REFERENCES project(id),
  role TEXT NOT NULL CHECK(role IN ('A','B','D')), created TEXT NOT NULL, PRIMARY KEY(project_id,role));
CREATE TABLE IF NOT EXISTS job(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, day_id INTEGER NOT NULL, card_id INTEGER REFERENCES card(id),
  state TEXT NOT NULL, reason TEXT, source_path TEXT, source_uuid TEXT, source_name TEXT, source_serial TEXT,
  roll TEXT, rel_dest TEXT, algo TEXT NOT NULL DEFAULT 'xxh64', created TEXT NOT NULL, started TEXT, finished TEXT,
  total_files INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER NOT NULL DEFAULT 0, source_verified INTEGER,
  unsafe INTEGER NOT NULL DEFAULT 0, guess_json TEXT, mhl_json TEXT, notes TEXT, body_serial TEXT,
  camera_id INTEGER, operator TEXT, card_label TEXT, identity TEXT NOT NULL DEFAULT 'resolved', identity_reason TEXT, meta_done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS job_dest(
  job_id INTEGER NOT NULL REFERENCES job(id), role TEXT NOT NULL, drive_id INTEGER, root TEXT,
  state TEXT NOT NULL DEFAULT 'pending', reason TEXT, verified_files INTEGER NOT NULL DEFAULT 0,
  mhl_ok INTEGER, mhl_path TEXT, finished TEXT, rel_dir TEXT, PRIMARY KEY(job_id,role));
CREATE TABLE IF NOT EXISTS job_file(
  job_id INTEGER NOT NULL REFERENCES job(id), rel TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER,
  src_hash TEXT, state TEXT NOT NULL DEFAULT 'pending', error TEXT, PRIMARY KEY(job_id,rel));
CREATE TABLE IF NOT EXISTS job_file_dest(
  job_id INTEGER NOT NULL, rel TEXT NOT NULL, role TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
  hash TEXT, error TEXT, verified_at TEXT, PRIMARY KEY(job_id,rel,role));
CREATE INDEX IF NOT EXISTS ix_jfd_state ON job_file_dest(job_id,role,state);
CREATE TABLE IF NOT EXISTS clip(
  job_id INTEGER NOT NULL, rel TEXT NOT NULL, meta_json TEXT, thumb TEXT, PRIMARY KEY(job_id,rel));
CREATE TABLE IF NOT EXISTS report(
  id INTEGER PRIMARY KEY, level TEXT NOT NULL, ref TEXT NOT NULL, rev INTEGER NOT NULL, fmt TEXT NOT NULL,
  path TEXT NOT NULL, sha256 TEXT, created TEXT NOT NULL, project_id INTEGER, UNIQUE(level,ref,rev,fmt));
CREATE TABLE IF NOT EXISTS job_dismiss(
  job_id INTEGER PRIMARY KEY, at TEXT NOT NULL, device TEXT, via TEXT, restored TEXT);
CREATE TABLE IF NOT EXISTS alert(
  id INTEGER PRIMARY KEY, dedupe TEXT, card_key TEXT, kind TEXT NOT NULL, level TEXT NOT NULL DEFAULT 'info',
  text TEXT NOT NULL, created TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, tg_state TEXT NOT NULL DEFAULT 'pending',
  tg_sent TEXT, tg_tries INTEGER NOT NULL DEFAULT 0, job_id INTEGER, project_id INTEGER);
CREATE INDEX IF NOT EXISTS ix_alert_dedupe ON alert(dedupe);
CREATE TABLE IF NOT EXISTS format_clear(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, job_id INTEGER NOT NULL, card_label TEXT, who TEXT NOT NULL, note TEXT);
CREATE TRIGGER IF NOT EXISTS format_clear_no_update BEFORE UPDATE ON format_clear BEGIN SELECT RAISE(ABORT,'format_clear is append-only'); END;
CREATE TRIGGER IF NOT EXISTS format_clear_no_delete BEFORE DELETE ON format_clear BEGIN SELECT RAISE(ABORT,'format_clear is append-only'); END;
CREATE TABLE IF NOT EXISTS door_log(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, agent TEXT NOT NULL, verb TEXT NOT NULL, args TEXT, outcome TEXT NOT NULL, undo TEXT);
CREATE TRIGGER IF NOT EXISTS door_log_no_update BEFORE UPDATE ON door_log BEGIN SELECT RAISE(ABORT,'door_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS door_log_no_delete BEFORE DELETE ON door_log BEGIN SELECT RAISE(ABORT,'door_log is append-only'); END;
CREATE TABLE IF NOT EXISTS disk_speed(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, job_id INTEGER, disk_key TEXT NOT NULL, disk_name TEXT, role TEXT, direction TEXT NOT NULL,
  bytes INTEGER NOT NULL, io_secs REAL, avg_mbs REAL NOT NULL, peak_mbs REAL, bus TEXT, fs TEXT);
CREATE INDEX IF NOT EXISTS ix_disk_speed ON disk_speed(disk_key,direction,id);
CREATE TRIGGER IF NOT EXISTS disk_speed_no_update BEFORE UPDATE ON disk_speed BEGIN SELECT RAISE(ABORT,'disk_speed is append-only'); END;
CREATE TRIGGER IF NOT EXISTS disk_speed_no_delete BEFORE DELETE ON disk_speed BEGIN SELECT RAISE(ABORT,'disk_speed is append-only'); END;
CREATE TABLE IF NOT EXISTS event(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, kind TEXT NOT NULL, job_id INTEGER, text TEXT);
CREATE TABLE IF NOT EXISTS slate_scan(
  job_id INTEGER NOT NULL, rel TEXT NOT NULL, at TEXT NOT NULL, found INTEGER NOT NULL, ms INTEGER, filled TEXT, PRIMARY KEY(job_id,rel));
CREATE TABLE IF NOT EXISTS av_sync(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, vjob INTEGER NOT NULL, vrel TEXT NOT NULL, state TEXT NOT NULL, links_json TEXT NOT NULL DEFAULT '[]',
  cand_json TEXT NOT NULL DEFAULT '[]', sig TEXT, created TEXT NOT NULL, pending INTEGER NOT NULL DEFAULT 0, note TEXT);
CREATE INDEX IF NOT EXISTS ix_av_sync_v ON av_sync(vjob, vrel, created);
CREATE TABLE IF NOT EXISTS card_clearance(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('sign','withdraw')), job_id INTEGER NOT NULL, withdraws_json TEXT, saw_json TEXT,
  card_key TEXT, card_label TEXT, camera_label TEXT, volume_uuid TEXT, who_json TEXT NOT NULL, note TEXT, seen_json TEXT, skipped_json TEXT, skip_reason TEXT,
  basis_json TEXT, basis_hash TEXT, via TEXT NOT NULL DEFAULT 'page', host TEXT, ts TEXT NOT NULL, ts_utc TEXT NOT NULL, legacy_src INTEGER);
CREATE INDEX IF NOT EXISTS ix_cc_job ON card_clearance(job_id);
CREATE TRIGGER IF NOT EXISTS card_clearance_no_update BEFORE UPDATE ON card_clearance WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'card_clearance is append-only'); END;
CREATE TRIGGER IF NOT EXISTS card_clearance_no_delete BEFORE DELETE ON card_clearance WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'card_clearance is append-only'); END;
CREATE TABLE IF NOT EXISTS gap_note(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('explain','reopen')), project_id INTEGER NOT NULL, camera_label TEXT NOT NULL,
  scope TEXT NOT NULL CHECK(scope IN ('clip','reel','card','unparsed')), keys_json TEXT NOT NULL, title TEXT, ref INTEGER, who TEXT NOT NULL, note TEXT NOT NULL,
  via TEXT NOT NULL DEFAULT 'page', host TEXT, ts TEXT NOT NULL, ts_utc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_gap_note ON gap_note(project_id, camera_label);
CREATE TRIGGER IF NOT EXISTS gap_note_no_update BEFORE UPDATE ON gap_note WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'gap_note is append-only'); END;
CREATE TRIGGER IF NOT EXISTS gap_note_no_delete BEFORE DELETE ON gap_note WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'gap_note is append-only'); END;
CREATE TABLE IF NOT EXISTS copy_erased(
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL, role TEXT NOT NULL, drive_uuid TEXT, drive_serial TEXT, drive_name TEXT,
  reason TEXT NOT NULL, by_who TEXT, host TEXT, ts TEXT NOT NULL, ts_utc TEXT NOT NULL, audit_ref TEXT);
CREATE INDEX IF NOT EXISTS ix_ce_job ON copy_erased(job_id, role);
CREATE TRIGGER IF NOT EXISTS copy_erased_no_update BEFORE UPDATE ON copy_erased WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'copy_erased is append-only'); END;
CREATE TRIGGER IF NOT EXISTS copy_erased_no_delete BEFORE DELETE ON copy_erased WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'copy_erased is append-only'); END;
CREATE TABLE IF NOT EXISTS project_delivery(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('set','withdraw')), project_id INTEGER NOT NULL,
  state TEXT CHECK(state IN ('delivered','archived')), where_kind TEXT CHECK(where_kind IN ('lto','cloud','post_house','other')),
  ref TEXT, note TEXT, who TEXT NOT NULL, on_date TEXT, ref_id INTEGER, host TEXT, ts TEXT NOT NULL, ts_utc TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_pd_project ON project_delivery(project_id, id);
CREATE TRIGGER IF NOT EXISTS project_delivery_no_update BEFORE UPDATE ON project_delivery WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'project_delivery is append-only'); END;
CREATE TRIGGER IF NOT EXISTS project_delivery_no_delete BEFORE DELETE ON project_delivery WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'project_delivery is append-only'); END;
CREATE TABLE IF NOT EXISTS track_name(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, scope TEXT NOT NULL, ref TEXT NOT NULL, ch INTEGER NOT NULL DEFAULT 0, field TEXT NOT NULL DEFAULT 'name',
  name TEXT NOT NULL DEFAULT '', from_name TEXT, supersedes INTEGER, who TEXT, via TEXT, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_track_name_k ON track_name(project_id, scope, ref, ch);
CREATE TABLE IF NOT EXISTS sync_layout(project_id INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT "", job_id INTEGER NOT NULL, rel TEXT NOT NULL, start_s REAL NOT NULL, PRIMARY KEY(project_id, job_id, rel));      -- where a clip sits while "Sync reorders" is off for its kind (written at the switch and at Sync; cleared when it is on)
CREATE TRIGGER IF NOT EXISTS track_name_no_update BEFORE UPDATE ON track_name WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'track_name is append-only'); END;
CREATE TRIGGER IF NOT EXISTS track_name_no_delete BEFORE DELETE ON track_name WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'track_name is append-only'); END;
CREATE TABLE IF NOT EXISTS pjob(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, kind TEXT NOT NULL DEFAULT 'dailies', preset_json TEXT NOT NULL, dest_json TEXT, state TEXT NOT NULL DEFAULT 'queued',
  pos REAL NOT NULL DEFAULT 0, created TEXT NOT NULL, started TEXT, finished TEXT, reason TEXT, auto INTEGER NOT NULL DEFAULT 0, bytes_out INTEGER NOT NULL DEFAULT 0, busy_secs REAL NOT NULL DEFAULT 0,
  override INTEGER NOT NULL DEFAULT 0, cpu_secs REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS pjob_clip(
  pjob INTEGER NOT NULL, job_id INTEGER NOT NULL, rel TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued', out_root TEXT, out_rel TEXT, verify_json TEXT, reason TEXT,
  frames INTEGER, bytes INTEGER, secs REAL, PRIMARY KEY(pjob, job_id, rel));
CREATE INDEX IF NOT EXISTS ix_pjob_state ON pjob(state, pos);
CREATE INDEX IF NOT EXISTS ix_job_file_size ON job_file(size);
CREATE TABLE IF NOT EXISTS collection(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('report','smart','manual')), source_json TEXT NOT NULL DEFAULT '{}', project_id INTEGER, ckey TEXT,
  created TEXT NOT NULL, deleted_at TEXT, restored_at TEXT, deleted_by INTEGER);
CREATE INDEX IF NOT EXISTS ix_collection_ckey ON collection(ckey);
CREATE TABLE IF NOT EXISTS project_tree(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, rev INTEGER NOT NULL, base_id INTEGER, json TEXT NOT NULL DEFAULT '{}', roll_reset_daily INTEGER NOT NULL DEFAULT 0,
  apply_from_day INTEGER, started_from TEXT, legacy INTEGER NOT NULL DEFAULT 0, merges TEXT NOT NULL DEFAULT '[]', who TEXT, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_project_tree ON project_tree(project_id, rev);
CREATE TRIGGER IF NOT EXISTS project_tree_no_update BEFORE UPDATE ON project_tree WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'project_tree is append-only'); END;
CREATE TRIGGER IF NOT EXISTS project_tree_no_delete BEFORE DELETE ON project_tree WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'project_tree is append-only'); END;
CREATE TABLE IF NOT EXISTS folder_tpl(
  id INTEGER PRIMARY KEY, tkey TEXT NOT NULL, name TEXT NOT NULL, json TEXT NOT NULL DEFAULT '{}', deleted INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_folder_tpl ON folder_tpl(tkey);
CREATE TRIGGER IF NOT EXISTS folder_tpl_no_update BEFORE UPDATE ON folder_tpl WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'folder_tpl is append-only'); END;
CREATE TRIGGER IF NOT EXISTS folder_tpl_no_delete BEFORE DELETE ON folder_tpl WHEN dit_applying()=0 BEGIN SELECT RAISE(ABORT,'folder_tpl is append-only'); END;
CREATE TABLE IF NOT EXISTS locate_run(
  run_id TEXT PRIMARY KEY, job_id INTEGER NOT NULL, rel TEXT NOT NULL, slot INTEGER NOT NULL DEFAULT 0, engine TEXT, opts TEXT, quick INTEGER NOT NULL DEFAULT 0,
  explicit INTEGER NOT NULL DEFAULT 0, frames_total INTEGER NOT NULL DEFAULT 0, dur_ms INTEGER, n_all INTEGER, ts TEXT, seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS locate_frame(
  run_id TEXT NOT NULL, t_ms INTEGER NOT NULL, grp TEXT NOT NULL, job_id INTEGER NOT NULL, rel TEXT NOT NULL, slot INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL,
  ref_ms INTEGER, boxes TEXT, tries INTEGER, err TEXT, seconds REAL, seq INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(run_id, t_ms, grp));
CREATE TABLE IF NOT EXISTS locate_queue(
  run_id TEXT NOT NULL DEFAULT '', job_id INTEGER NOT NULL, rel TEXT NOT NULL, stage TEXT NOT NULL, prio INTEGER NOT NULL DEFAULT 5, ord INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'queued', explicit INTEGER NOT NULL DEFAULT 0, opts TEXT, quick INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(run_id, job_id, rel, stage));
CREATE TABLE IF NOT EXISTS locate_fail(
  run_id TEXT NOT NULL, t_ms INTEGER NOT NULL, grp TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, last_err TEXT, next_try_ts REAL, PRIMARY KEY(run_id, t_ms, grp));
CREATE TABLE IF NOT EXISTS locate_clip_fail(job_id INTEGER NOT NULL, rel TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, next_try_ts REAL, PRIMARY KEY(job_id, rel));
CREATE TABLE IF NOT EXISTS locate_tag(job_id INTEGER NOT NULL, rel TEXT NOT NULL, label TEXT NOT NULL, frames INTEGER NOT NULL, of_frames INTEGER NOT NULL, max_count INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS locate_clip(job_id INTEGER NOT NULL, rel TEXT NOT NULL, run_id TEXT, state TEXT, pct REAL, covered INTEGER, frames_total INTEGER, skip_pct REAL, looked INTEGER, ts TEXT, PRIMARY KEY(job_id, rel));
CREATE TABLE IF NOT EXISTS locate_sync_cur(peer_uuid TEXT NOT NULL, author INTEGER NOT NULL, db_id TEXT, after INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(peer_uuid, author));
CREATE TABLE IF NOT EXISTS locate_project_opt(project_id INTEGER PRIMARY KEY, opts TEXT, ts TEXT);
CREATE INDEX IF NOT EXISTS ix_lf_slot_seq ON locate_frame(slot, seq);
CREATE INDEX IF NOT EXISTS ix_lf_clip ON locate_frame(job_id, rel);
CREATE INDEX IF NOT EXISTS ix_lf_run ON locate_frame(run_id);
CREATE INDEX IF NOT EXISTS ix_lr_slot_seq ON locate_run(slot, seq);
CREATE INDEX IF NOT EXISTS ix_lr_clip ON locate_run(job_id, rel);
CREATE INDEX IF NOT EXISTS ix_lt_label ON locate_tag(label);
CREATE INDEX IF NOT EXISTS ix_lt_clip ON locate_tag(job_id, rel);
CREATE INDEX IF NOT EXISTS ix_lq_order ON locate_queue(state, prio, ord);
CREATE TABLE IF NOT EXISTS clip_link(job_id INTEGER NOT NULL, rel TEXT NOT NULL, path TEXT NOT NULL, quality TEXT, batch TEXT, ts TEXT NOT NULL, PRIMARY KEY(job_id, rel));
CREATE TABLE IF NOT EXISTS dest_link(job_id INTEGER NOT NULL, role TEXT NOT NULL, root TEXT NOT NULL, rel_dir TEXT NOT NULL DEFAULT '', batch TEXT, ts TEXT NOT NULL, PRIMARY KEY(job_id, role));
CREATE TABLE IF NOT EXISTS relink_log(id INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL, job_id INTEGER, role TEXT, rel TEXT, old_json TEXT, new_json TEXT, quality TEXT, undone INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_relink_batch ON relink_log(batch);
"""

_local = threading.local()
_wlock = threading.RLock()
_path = None

def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())

def init(path=None):
    global _path
    _path = path or config.db_path()
    config.makedirs(os.path.dirname(_path))
    c = conn()
    _guard_schema_version(c)
    c.executescript(SCHEMA)
    sql = (c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='drive_choice'").fetchone() or [""])[0] or ""
    if "off_limits" not in sql:                          # roles are his now (2026-11-10): the role CHECK gains 'off_limits'. SQLite cannot alter a CHECK, so the table is rebuilt once, rows kept as they are.
        cols = [r[1] for r in c.execute("PRAGMA table_info(drive_choice)")]
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("ALTER TABLE drive_choice RENAME TO drive_choice_old")
            c.execute(sql.replace("'ignore'))", "'ignore','off_limits'))", 1).replace("CREATE TABLE drive_choice_old", "CREATE TABLE drive_choice").replace("CREATE TABLE \"drive_choice_old\"", "CREATE TABLE drive_choice"))
            c.execute("INSERT INTO drive_choice(%s) SELECT %s FROM drive_choice_old" % (",".join(cols), ",".join(cols)))
            c.execute("DROP TABLE drive_choice_old")
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.executescript(SCHEMA)                           # the two indexes come back
    have = {r[1] for r in c.execute("PRAGMA table_info(camera)")}
    for col, ddl in (("model_id", "TEXT"), ("rented", "INTEGER NOT NULL DEFAULT 0")):     # catalogue model + hired unit flag (2026-11-01)
        if col not in have:
            c.execute("ALTER TABLE camera ADD COLUMN %s %s" % (col, ddl))
    if "decode_json" not in {r[1] for r in c.execute("PRAGMA table_info(job)")}:       # decode counts for the tile and the clearance validity check (card safety, 2026-11-08)
        c.execute("ALTER TABLE job ADD COLUMN decode_json TEXT")
    for tbl, cols in (("camera", (("slug", "TEXT"),)),                                      # folder structure builder (2026-11-09): the camera name used in folder names, stable once its first card is offloaded
                      ("job", (("day_n", "INTEGER"), ("day_date", "TEXT"), ("roll_no", "INTEGER"), ("cam_slug", "TEXT"), ("kind", "TEXT"), ("layout_json", "TEXT"),
                               ("tree_rev", "INTEGER"), ("card_json", "TEXT"), ("role_choice", "TEXT")))):
        have_t = {r[1] for r in c.execute("PRAGMA table_info(%s)" % tbl)}
        for col, ddl in cols:
            if col not in have_t:
                c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (tbl, col, ddl))
    if "details_json" not in {r[1] for r in c.execute("PRAGMA table_info(project)")}:       # production company, producer, director, DOP, DIT, 1st AC, location (2026-11-10): ONE column, replicated with the row
        c.execute("ALTER TABLE project ADD COLUMN details_json TEXT")
    for t in ("project", "shoot_day", "camera"):            # expected recording settings per level (calculator wiring, 2026-11-07)
        if "expected_json" not in {r[1] for r in c.execute("PRAGMA table_info(%s)" % t)}:
            c.execute("ALTER TABLE %s ADD COLUMN expected_json TEXT" % t)
    if config.LEGACY_ASSETS_URL and c.execute("SELECT 1 FROM setting WHERE key='assets_url'").fetchone() is None and c.execute("SELECT 1 FROM gear WHERE origin='assets' LIMIT 1").fetchone():
        c.execute("INSERT INTO setting(key,value) VALUES('assets_url',?)", (json.dumps(config.LEGACY_ASSETS_URL),))      # an existing install keeps its gear source
    ensure_id_hwm(c)
    c.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)       # the ONE numbered schema version; everything above is migration step SCHEMA_VERSION and stays idempotent
    c.commit()


# . PRAGMA user_version is the schema version of this file. 0 = a database made before the number existed (or a brand-new empty one).
# 1 = everything in init() above. A NEW structural change = a new numbered step in init() and SCHEMA_VERSION + 1.
SCHEMA_VERSION = 1
BACKUPS_KEPT = 5


class SchemaTooNew(RuntimeError):
    """The database was written by a NEWER version of the app: this older version refuses to open it (it would not understand it, and could damage it)."""


def schema_version(c=None):
    return int((c or conn()).execute("PRAGMA user_version").fetchone()[0])


def _guard_schema_version(c):
    """Before any change: refuse a database from a newer app; take a restore copy (VACUUM INTO, a consistent file) before an older one is migrated.
    A brand-new empty database has nothing worth a copy. If the copy cannot be made the migration does NOT run."""
    v = schema_version(c)
    if v > SCHEMA_VERSION:
        raise SchemaTooNew("this database is from a newer version of 2T5 DIT+ (database version %d, this app understands up to %d). Install the newer version again; nothing was changed." % (v, SCHEMA_VERSION))
    if v == SCHEMA_VERSION:
        return
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
        return
    d = os.path.join(os.path.dirname(_path), "pre-migrate")
    config.makedirs(d)
    dst = os.path.join(d, "dit-v%d-to-v%d-%s.db" % (v, SCHEMA_VERSION, time.strftime("%Y%m%d-%H%M%S")))
    c.execute("VACUUM INTO ?", (dst,))
    old = sorted(f for f in os.listdir(d) if f.startswith("dit-v") and f.endswith(".db"))
    for f in old[:-BACKUPS_KEPT]:                                # only the copies of THIS folder, oldest first; never anything else
        try:
            os.rename(os.path.join(d, f), os.path.join(d, f[:-3] + ".old"))
        except OSError:
            pass


_conns = {}                       # thread ident -> (Thread, connection): a request thread that has ended must give its connection (3 file handles) back
_conns_lock = threading.Lock()


def _reap_dead_conns():
    """Close the connection of every thread that has finished. Thread-local storage alone did not free them (live 2026-11-10: 316 open files, the 256 limit, every request 500)."""
    with _conns_lock:
        for ident, (t, c) in list(_conns.items()):
            if not t.is_alive():
                _conns.pop(ident, None)
                try:
                    c.close()
                except Exception:
                    pass


def open_conn_count():
    with _conns_lock:
        return len(_conns)


def conn():
    c = getattr(_local, "c", None)
    if c is None or getattr(_local, "p", None) != _path:
        _reap_dead_conns()
        c = sqlite3.connect(_path, timeout=30, isolation_level=None, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA foreign_keys=OFF")
        from . import dual
        dual.register_functions(c, _local)            # dit_applying / dit_slot / dit_stamp: used only by the dual-active triggers
        _local.c, _local.p = c, _path
        with _conns_lock:
            old = _conns.get(threading.get_ident())
            _conns[threading.get_ident()] = (threading.current_thread(), c)
        if old and old[1] is not c:
            try:
                old[1].close()                        # the same thread switched database (tests): the old one is not used again
            except Exception:
                pass
    return c

def q(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]

def one(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None

_ID_TABLES = ("project", "shoot_day", "camera", "card", "drive", "job", "report", "alert", "event", "av_sync", "card_clearance", "gap_note", "copy_erased", "project_delivery", "track_name", "collection", "project_tree", "folder_tpl")
_INS = re.compile(r"^\s*INSERT\s+INTO\s+(\w+)\s*\(([^)]*)\)\s*VALUES\s*\(", re.I)


def _with_id(sql):
    """Dual-active: a new row of an id table gets its id inside the same statement, MAX(id)+1 within this Mac's id range, so it heals
    itself after any restore and cannot land in the other Mac's range. No-op unless this Mac has a node identity."""
    if node.slot() < 0:
        return sql
    m = _INS.match(sql)
    if not m or m.group(1) not in _ID_TABLES or "id" in [x.strip() for x in m.group(2).split(",")]:
        return sql
    lo, hi = node.id_range()
    t = m.group(1)
    # NEVER REUSE AN ID (2026-11-10: a clean slate deleted the newest rows, MAX(id)+1 handed their ids out again, and the other Mac refused his new project as "already forgotten").
    # The next id is above BOTH the largest id present and the largest id this Mac ever allocated in its range (id_hwm, kept by an insert trigger and never lowered by a delete).
    return ("INSERT INTO %s(id,%s) VALUES((SELECT MAX(COALESCE((SELECT MAX(id)+1 FROM %s WHERE id>=%d AND id<%d),%d), COALESCE((SELECT hi+1 FROM id_hwm WHERE k='%s|%d'),%d)))," %
            (t, m.group(2), t, lo, hi, lo, t, lo >> 40, lo)) + sql[m.end():]


def ensure_id_hwm(c=None):
    """The persistent high-water mark of every id table, per Mac id range (key 'table|slot'). Idempotent; called at every start and after a table rebuild. A delete never lowers it."""
    c = c or conn()
    c.execute("CREATE TABLE IF NOT EXISTS id_hwm(k TEXT PRIMARY KEY, hi INTEGER NOT NULL)")
    have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in _ID_TABLES:
        if t not in have:
            continue
        c.execute("CREATE TRIGGER IF NOT EXISTS hwm_%s AFTER INSERT ON %s BEGIN INSERT INTO id_hwm(k,hi) VALUES('%s|'||(NEW.id>>40),NEW.id) ON CONFLICT(k) DO UPDATE SET hi=MAX(hi,NEW.id); END" % (t, t, t))
        c.execute("INSERT INTO id_hwm(k,hi) SELECT '%s|'||(id>>40), MAX(id) FROM %s WHERE id IS NOT NULL GROUP BY id>>40 ON CONFLICT(k) DO UPDATE SET hi=MAX(hi,excluded.hi)" % (t, t))


def bump_id_hwm(table, slot, hi):
    """Raise (never lower) the mark of one table in one Mac's range: used for ids a clean slate removed."""
    conn().execute("INSERT INTO id_hwm(k,hi) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET hi=MAX(hi,excluded.hi)", ("%s|%d" % (table, slot), int(hi)))


def run(sql, args=()):
    with _wlock:
        cur = conn().execute(_with_id(sql), args)
        return cur.lastrowid

def many(sql, rows):
    with _wlock:
        conn().executemany(sql, rows)

def tx(fn):
    with _wlock:
        c = conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            r = fn(c)
            c.execute("COMMIT")
            return r
        except BaseException:
            c.execute("ROLLBACK")
            raise

def update_meta(job_id, rel, fn):
    """The one way to change a clip's meta_json: read, change and write back inside ONE write transaction, so two writers on the same row
    (a person's edit, the proxy state, a slate reading, an agent fill) can never drop each other's keys. `fn(m)` changes the dict in place
    (or returns a replacement dict); its return value is handed back as (m, fn_result). Raises KeyError when the clip is not there."""
    def go(c):
        r = c.execute("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, rel)).fetchone()
        if r is None:
            raise KeyError("no such clip")
        m = json.loads(r[0] or "{}")
        out = fn(m)
        if isinstance(out, dict):
            m = out
        c.execute("UPDATE clip SET meta_json=? WHERE job_id=? AND rel=?", (json.dumps(m), job_id, rel))
        return m
    with _wlock:
        c = conn()
        if c.in_transaction:                      # already inside a caller's transaction: join it
            return go(c)
        return tx(go)


class MetaDict(dict):
    """A clip's meta dict that remembers what it looked like when read (`base`), so save_meta() can tell which keys the caller really changed."""
    base = None


def read_meta(job_id, rel):
    r = one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (job_id, rel))
    if r is None:
        raise KeyError("no such clip")
    raw = r["meta_json"] or "{}"
    m = MetaDict(json.loads(raw))
    m.base = json.loads(raw)
    return m


def _three_way(base, mine, fresh, nest=("user",), entries=False):
    out = dict(fresh)
    for k in set(base) | set(mine):
        b, mv = base.get(k), mine.get(k)
        if mv == b:
            continue                                  # the caller did not touch it: whatever is stored now stays
        if k not in mine:
            out.pop(k, None)
        elif k in nest and isinstance(mv, dict) and isinstance(b if b is not None else {}, dict) and isinstance(fresh.get(k) or {}, dict):
            out[k] = _three_way(b or {}, mv, fresh.get(k) or {}, nest=(), entries=(k == "user"))
        elif entries and k in fresh and fresh[k] != b:
            from . import dual                        # both sides changed the same slate field: a person beats a machine, then the newer stamp (same rule as the Mac-to-Mac merge)
            out[k] = fresh[k] if dual.entry_key(fresh[k]) > dual.entry_key(mv) else mv
        else:
            out[k] = mv
    return out


def save_meta(job_id, rel, m):
    """Write back a dict from read_meta(): only the keys the caller changed since reading are written, on top of what is stored NOW."""
    base = getattr(m, "base", None)
    if base is None:
        return update_meta(job_id, rel, lambda _: dict(m))
    return update_meta(job_id, rel, lambda cur: _three_way(base, m, cur))


def num_setting(key, default):
    """A numeric setting; a stored value that is not a number (a hand-edited database, an older build) falls back to the default instead of raising."""
    v = get_setting(key, default)
    try:
        if isinstance(v, bool):
            raise ValueError
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            raise ValueError
        return f
    except (TypeError, ValueError):
        return float(default)


def get_setting(key, default=None):
    r = one("SELECT value FROM setting WHERE key=?", (key,))
    if r is None:
        return config.DEFAULTS.get(key, default)
    try:
        return json.loads(r["value"])
    except ValueError:
        return r["value"]

def set_setting(key, value):
    run("INSERT INTO setting(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

def event(kind, text="", job_id=None):
    run("INSERT INTO event(ts,kind,job_id,text) VALUES(?,?,?,?)", (now(), kind, job_id, text))
