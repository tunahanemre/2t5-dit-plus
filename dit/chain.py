"""The automatic chain. Plugging a card in is enough:

  mount event -> classify -> (card) read-only remount -> identify (card identity + what is on it) -> job ->
  copy to every connected assigned drive, reading the card once -> read-back verify -> source check -> MHL -> metadata ->
  reports -> alerts -> 'safe to eject' (only with two verified copies).

Identity never blocks footage safety: an unknown card or disagreeing evidence is copied into <project>/_UNRESOLVED/ and
the user resolves it later with one choice (a rename on the same drive; checksums kept, nothing re-copied).
Only an inactive project or no connected assigned drive holds a job back; it then starts by itself when a drive arrives.
"""
from __future__ import annotations
import json, logging, os, re, subprocess, threading, time
from . import projroot, scratch, config, db, guard, volumes, engine, ident, notify, audit, mhl, clipmeta, meta, gear, live, wildcards, slatereader, choice, visible, foldertree, cardinfo, cleanslate, purge, dupcard, dupremove, role as rolemod

log = logging.getLogger("dit.chain")


def _gap_bump():
    """Something the gap report reads changed (camera of a card, clip dates): drop the cached report. Never raises."""
    try:
        from . import gaps
        gaps.bump()
    except Exception:
        log.exception("gap cache")
TERMINAL = ("done",)
OPEN_STATES = ("queued", "waiting", "running", "paused", "blocked", "one_copy", "attention", "mhl_error", "failed")
WAIT_CARD = "waiting for the card: "          # a job paused because the card went away; only the card coming back (or Retry) wakes it
REVERIFY_BAD = "re-verify found a problem"      # job_dest.reason on a copy that a re-read found damaged or missing: that copy no longer counts as verified
PROJECT_RE = re.compile(r"^\d{4}-\d{2}-[A-Z0-9]{2,10}(-[A-Z0-9]+)*$")


def base_name(n):
    """macOS names a re-plugged volume 'NAME 1', 'NAME 2' when the old mount point lingers; the card is still NAME."""
    return re.sub(r" \d+$", "", n or "")


def slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "", (s or "").title()) or "X"


def _poke_unmounted():
    """A disk appeared or went away (the volume watcher's attach / detach): the connected-but-not-mounted list is rescanned soon, not on a timer (dit/unmounted.py)."""
    try:
        from . import unmounted
        unmounted.poke()
    except Exception:
        pass


class KeepAwake:
    """No idle sleep while a job runs (caffeinate -i -s: -s holds on AC power). A closed lid on battery still sleeps."""
    def __init__(self):
        self.n, self.p, self.lock = 0, None, threading.Lock()

    def acquire(self):
        with self.lock:
            self.n += 1
            if self.n == 1 and db.get_setting("keep_awake", True):
                try:
                    self.p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", "-m"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    self.p = None

    def release(self):
        with self.lock:
            self.n = max(0, self.n - 1)
            if self.n == 0 and self.p:
                self.p.terminate(); self.p = None

    @property
    def active(self):
        return self.n > 0


class Hub:
    def __init__(self, volumes_dir=None, hooks=None):
        self.volumes_dir = volumes_dir or config.VOLUMES
        self.vols = {}
        self.running = {}
        self.post_phase = set()          # job ids whose state is committed 'done' and that are only building thumbnails / metadata / reports (still in `running`)
        self.card_back_while_running = set()      # job ids whose card was plugged back while the job was still finishing (state settled, thread not yet gone): schedule() was a no-op then, so the run looks again when it ends (audit N1)
        self.hooks = hooks or {}
        self.lock = threading.RLock()
        self.ignore = {}
        self.keep = KeepAwake()
        self.watcher = None
        self.boot_mounts = set()
        self._starting = set()                     # mounts whose _on_card is running for a release (resume_waiting): one at a time per card
        self._silenced = set()
        self.last_wake = None
        self.tasks = {}                       # reverify / index tasks
        self.indexer = None
        self.format_notes = {}               # volume name (lower case) -> "Formatted by DIT+ today": shown with the ask-once prompt of a drive this app just formatted
        self.format_holds = []               # drive format (dit/driveformat.py): {mounts, wholes, until}; while a hold is live no attach / detach event for that drive is acted on (no ask-once, no card detection, no re-index)
        self._stop = threading.Event()

    # ---- drive format hold -----------------------------------------------
    def hold_format(self, mounts=(), wholes=()):
        """Hold a drive's mount events while it is probed or formatted. -> a token for release_format."""
        h = {"mounts": {m for m in mounts if m}, "wholes": {w for w in wholes if w}, "until": None}
        with self.lock:
            self.format_holds.append(h)
        return h

    def release_format(self, h, grace=6.0):
        """The hold ends `grace` seconds from now (the watcher's late events for the same drive are still swallowed), then it is dropped."""
        with self.lock:
            h["until"] = time.time() + grace

    def format_held(self, mount=None, v=None):
        now = time.time()
        with self.lock:
            self.format_holds[:] = [h for h in self.format_holds if h["until"] is None or h["until"] > now]
            for h in self.format_holds:
                if mount and mount in h["mounts"]:
                    return True
                if v and v.get("whole_disk") and v["whole_disk"] in h["wholes"]:
                    return True
        return False

    # ---- lifecycle -------------------------------------------------------
    def start(self):
        if not rolemod.may_offload():
            raise RuntimeError("this machine's role is %r, not primary: it never starts the copier (see dit/role.py)" % rolemod.role())
        db.init()
        config.ensure_dirs()
        for step in (lambda: cleanslate.run(self), cleanslate.after_upgrade, lambda: purge.after_upgrade_purge(self), choice.refresh_registry, choice.seed_roles, choice.repair_stale_system_ignores_once, choice.seed_once, choice.cleanup_seeded_once, choice.cleanup_system_prompts_once, foldertree.snapshot_legacy, foldertree.backfill_slugs):      # database rows only: touch no volume (see dit/choice.py). A failure here (audit log, a locked DB) must never keep the server down:
            try:                                                          # the step logs, start goes on, and its once-flag is not stamped, so the next start tries again
                step()
            except Exception:
                log.exception("start-up step %s failed; carrying on", getattr(step, "__name__", step))
        for j in db.q("SELECT id FROM job WHERE state='running'"):
            db.run("UPDATE job SET state='paused', reason='the server restarted; resumes by itself' WHERE id=?", (j["id"],))
        notify.start()
        self.watcher = volumes.Watcher(self.on_change, self.volumes_dir)
        self.watcher.start()
        self.house = threading.Thread(target=self._housekeeping, daemon=True, name="dit-house")
        self.house.start()
        from . import avsync                       # sound/video matching: wakes by itself whenever the evidence changes (a card, a slate, a timecode, a peer's rows)
        self.avsync = avsync.Worker(self)
        self.avsync.start()
        avsync.kick()
        from . import dailies                       # proxies / dailies queue + the player proxy: background, battery-aware, never while a card copies
        self.dailies = dailies.Worker(self)
        self.dailies.start()
        try:                                        # the object finder: one engine thread per Mac (it does nothing until the user switches it on and a model is chosen) and the small sync puller
            from . import locate, locate_sync
            self.locate = locate.Engine(copy_busy=self._locate_copy_busy, keep=self.keep)
            locate.ENGINE = self.locate
            self.locate_thread = threading.Thread(target=self.locate.run_forever, daemon=True, name="dit-locate")
            self.locate_thread.start()
            self.locate_sync = locate_sync.Puller(self._locate_peers, on_applied=self.locate.wake.set)
            self.locate_sync.start()
        except Exception:
            log.exception("object finder did not start; carrying on")

    def _locate_copy_busy(self):
        """A card copy / verify / offload is running: the object finder sends no new prompt (spec 4.1)."""
        return bool(self.running)

    def _locate_peers(self):
        try:
            from . import dual
            s = dual.SYNC
            return [(p, p) for p in (s.peers if s is not None else [])]
        except Exception:
            return []

    def stop(self):
        """Used by tests and clean shutdown: stop the background threads (jobs in flight are paused, not abandoned)."""
        self._stop.set()
        if getattr(self, "avsync", None):
            self.avsync.stop()
        if getattr(self, "dailies", None):
            self.dailies.stop()
        if getattr(self, "locate", None):
            self.locate.stop_ev.set()
            self.locate.wake.set()
            self.locate_sync.stop_ev.set()
            try:
                self.locate_thread.join(8)
            except Exception:
                pass
            from . import locate as _loc
            if _loc.ENGINE is self.locate:
                _loc.ENGINE = None
        for r in list(self.running.values()):
            r["stop"].set()
        if self.watcher:
            self.watcher.stop.set()
        notify.stop()
        slatereader.stop()

    def sweep_done_jobs(self):
        """One read-only pass over finished jobs (audit N4): a job marked done / one_copy under the old C1/N1 bug may lack files on a copy. List them as ONE alert each
        so the card can still be offloaded again while it exists. Changes no job state. Returns the job ids found."""
        bad = []
        settled_projects = {}
        for j in db.q("SELECT id,state,card_label,source_name,project_id FROM job WHERE state IN ('done','one_copy') ORDER BY id"):
            pid = j["project_id"]
            if pid not in settled_projects:
                settled_projects[pid] = visible.project_settled(pid)
            if settled_projects[pid]:
                continue                                          # project level: a deleted project whose jobs are ALL settled raises nothing; one with an unsettled job is still checked
            miss = {}
            for d in db.q("SELECT role FROM job_dest WHERE job_id=? AND state='complete' AND role IN ('A','B')", (j["id"],)):
                m = engine.missing_files(j["id"], d["role"])
                if m:
                    miss[d["role"]] = m
            if miss:
                bad.append(j["id"])
                txt = "Job %d (%s) is marked %s, but " % (j["id"], j.get("card_label") or j.get("source_name"), j["state"]) + "; ".join("copy %s lacks %d file(s) (e.g. %s)" % (r, len(m), m[0].split("/")[-1]) for r, m in sorted(miss.items())) + ". Offload that card again while it still exists."
                notify.alert("done_job_incomplete", txt, card_key=self.job_view_key(j["id"]), level="bad", dedupe="donejob:%s:%s:%s" % (j["id"], j.get("source_name"), j.get("card_label")), job_id=j["id"])
        return bad

    def _housekeeping(self):
        last_gear = 0
        try:
            self.sweep_done_jobs()
        except Exception:
            log.exception("sweep of finished jobs")
        while not self._stop.wait(20):
            try:
                choice.refresh_registry()                  # the roles are his and replicate from the other Mac: read the current ones (also loaded at start and after every local change). Not in _attach: a database read there delayed a returning card.
                self.low_space_check()
                self.reconcile_jobs()
                try:
                    from . import gaps
                    gaps.raise_alerts()                    # an unexplained gap that stayed open long enough: one info alert, resolved by itself
                except Exception:
                    log.exception("gap alerts")
                try:
                    from . import syncstatus
                    syncstatus.raise_sound_card_alerts()   # a shooting day with pictures waiting for a sound card that never came: one info alert, resolved by itself
                except Exception:
                    log.exception("sound card alerts")
                if gear.enabled() and time.time() - last_gear > float(db.get_setting("gear_refresh_min", 30)) * 60:
                    last_gear = time.time()
                    gear.refresh()                 # offline: the cached list stays; new gear added on set is pushed to Assets when it can be reached
                    gear.push_new()
            except Exception:
                log.exception("housekeeping")

    def on_change(self, added, removed, why):
        if why == "wake":
            self.last_wake = time.time()
            audit.log("wake", note="reconciling cards and drives")
        if why == "start":
            self.boot_mounts = set(added)           # mounted before this server started: a restart must not disturb them (see _on_card)
        for m in removed:
            self._detach(m)
        for m in added:
            threading.Thread(target=self._safe, args=(self._attach, m), daemon=True).start()
        if added or why in ("start", "wake"):             # a known drive (same volume UUID) is back, maybe at another mount path: its clips relink by themselves
            threading.Thread(target=self._safe, args=(self._relink_auto,), daemon=True).start()
        if why == "wake" and not added:
            threading.Thread(target=self._safe, args=(self.reconcile_jobs,), daemon=True).start()

    def _relink_auto(self):
        from . import relink
        time.sleep(1.5)                                   # the mount settles first (a mount fires several events)
        relink.auto()

    def _safe(self, fn, *a):
        try:
            fn(*a)
        except Exception:
            log.exception("handler %s", getattr(fn, "__name__", fn))

    # ---- helpers ---------------------------------------------------------
    def active_project(self, pid=None):
        pid = pid or db.get_setting("active_project_id")
        if not pid:
            return None
        p = db.one("SELECT * FROM project WHERE id=? AND status='open'", (pid,))
        if p and p.get("deleted_at") and (not p.get("restored_at") or p["restored_at"] < p["deleted_at"]):
            return None                            # a deleted project is never the active one: a card must not offload into a project nobody can see (restoring it brings it back)
        return p

    def active_day(self, project, create=True):
        today = time.strftime("%Y-%m-%d")
        d = db.one("SELECT * FROM shoot_day WHERE project_id=? AND status='open' ORDER BY n DESC LIMIT 1", (project["id"],))
        if d and d["date"] == today:
            return d
        if d and not db.get_setting("auto_open_day", True):
            return d
        if not create:
            return d
        if d:                                 # yesterday's day is still open: close it, open today's
            db.run("UPDATE shoot_day SET status='closed', closed=? WHERE id=?", (db.now(), d["id"]))
        n = (db.one("SELECT COALESCE(MAX(n),0) m FROM shoot_day WHERE project_id=?", (project["id"],))["m"]) + 1
        did = db.run("INSERT INTO shoot_day(project_id,n,date,label) VALUES(?,?,?,?)", (project["id"], n, today, "opened automatically by the first card"))
        audit.log("day_open", project=project["name"], n=n)
        from . import dual
        dual.renumber_days(project["id"])
        return db.one("SELECT * FROM shoot_day WHERE id=?", (did,))

    def card_key(self, job):
        bits = [b for b in (job.get("camera_label"), job.get("card_label"), job.get("roll") and "roll " + job["roll"]) if b]
        return " · ".join(bits) or job.get("source_name") or "card"

    def job_view_key(self, job_id):
        j = db.one("SELECT j.*, c.label camera_label FROM job j LEFT JOIN camera c ON c.id=j.camera_id WHERE j.id=?", (job_id,))
        return self.card_key(j) if j else "card"

    # ---- drives ----------------------------------------------------------
    def register_drive(self, v):
        row = None
        if v.get("hw_serial") or v.get("volume_uuid"):
            for r in db.q("SELECT * FROM drive"):
                if (v.get("volume_uuid") and r["volume_uuid"] == v["volume_uuid"]) or \
                   (v.get("hw_serial") and r["hw_serial"] == v["hw_serial"] and (not r["volume_uuid"] or not v.get("volume_uuid") or r["volume_uuid"] == v["volume_uuid"]) and r["name"] == v["name"]):
                    row = r; break
        if row is None:
            for r in db.q("SELECT * FROM drive WHERE name=?", (v["name"],)):
                if not r["hw_serial"] and not r["volume_uuid"]:
                    row = r; break
        tok = guard.sentinel_of(v["mount"])
        sid = None
        if tok:
            try: sid = open(os.path.join(v["mount"], tok)).read().strip()[:80]
            except OSError: pass
        if row is None:
            did = db.run("INSERT INTO drive(name,hw_serial,volume_uuid,capacity,sentinel_id,first_seen,last_seen) VALUES(?,?,?,?,?,?,?)",
                         (v["name"], v.get("hw_serial"), v.get("volume_uuid"), v.get("capacity"), sid, db.now(), db.now()))
        else:
            did = row["id"]
            db.run("UPDATE drive SET name=?, hw_serial=COALESCE(?,hw_serial), volume_uuid=COALESCE(?,volume_uuid), capacity=?, sentinel_id=COALESCE(?,sentinel_id), last_seen=? WHERE id=?",
                   (v["name"], v.get("hw_serial"), v.get("volume_uuid"), v.get("capacity"), sid, db.now(), did))
        return db.one("SELECT * FROM drive WHERE id=?", (did,))

    def vol_of_drive(self, drive):
        for m, v in self.vols.items():
            if v.get("kind") == "drive" and v.get("drive_id") == drive["id"] and os.path.isdir(m):
                return v
        return None

    def assignments(self, project_id):
        out = {"A": None, "B": None, "D": None}
        for a in db.q("SELECT a.role, d.* FROM drive_assign a JOIN drive d ON d.id=a.drive_id WHERE a.project_id=?", (project_id,)):
            out[a["role"]] = a
        return out

    NO_DRIVE_MSG = "No backup drive selected. Choose at least one backup drive for this project (Copy A or Copy B), then press Start. Nothing was copied."

    def backup_ready(self, project_id):
        """(ready roles, notes): which of Copy A / Copy B can take a copy RIGHT NOW (assigned to the project, connected, proven, not under Format). A card is never started,
        and no job is made for it, while this list is empty (fix/no-target-no-copied, 2026-11-10: a card must never look copied when nothing was copied)."""
        assign = self.assignments(project_id) if project_id else {"A": None, "B": None}
        ready, notes = [], {}
        for role in ("A", "B"):
            row = assign.get(role)
            if not row:
                notes[role] = "Copy %s is not assigned to this project" % role
                continue
            v = self.vol_of_drive(row)
            if not v:
                notes[role] = "Copy %s drive (%s) is not connected" % (role, row["name"])
                continue
            if self.format_held(v["mount"], v):
                notes[role] = "Copy %s drive %s is being formatted" % (role, row["name"])
                continue
            why = guard.prove(v["mount"])
            if why:
                notes[role] = "Copy %s drive %s: %s" % (role, row["name"], why)
                continue
            ready.append(role)
        return ready, notes

    def _hold_no_target(self, v, notes):
        """A card that has no backup drive to go to: no job, no copy. It waits (the Card ready panel says why and lets him choose the drives) and starts by itself
        once a drive is chosen when card_start is automatic."""
        v["awaiting_copy"] = True
        v["no_target"] = True
        v["awaiting_after_job"] = (db.one("SELECT MAX(id) m FROM job WHERE source_uuid=?", (v["volume_uuid"],))["m"] or 0) if v.get("volume_uuid") else 0
        self.vols[v["mount"]] = v
        audit.log("card_waiting", name=v["name"], mount=v["mount"], note="no backup drive selected or connected: no job made, nothing copied")
        notify.alert("card_waiting_drive", "%s is waiting for a backup drive. Nothing has been copied. Choose a backup drive on the Offload page." % v["name"],
                     card_key=v["name"], level="warn", dedupe="cardnodrive:%s" % (v.get("drive_key") or v["name"]), telegram=False)

    def resume_no_target(self):
        """A drive became usable: every card held for the lack of one is released. Automatic card_start starts it; 'ask' leaves the Start button to him."""
        proj = self.active_project()
        if not proj:
            return
        ready, _ = self.backup_ready(proj["id"])
        if not ready:
            return
        start, cleared = [], []
        with self.lock:
            for m, v in list(self.vols.items()):
                if v.get("kind") == "card" and v.get("no_target"):
                    v.pop("no_target", None)
                    cleared.append(v)
                    if db.get_setting("card_start", "ask") == "auto":
                        v.pop("awaiting_copy", None)
                        start.append(v)
        for v in cleared:
            notify.resolve("cardnodrive:%s" % (v.get("drive_key") or v["name"]))
        for v in start:
            threading.Thread(target=self._safe, args=(self._run_start, v), daemon=True).start()

    def _run_start(self, v):
        """_on_card for a release, one at a time per mount (a second reconcile pass must not start the same card twice)."""
        m = v["mount"]
        with self.lock:
            if m in self._starting:
                return
            self._starting.add(m)
        try:
            self._on_card(v, True, True)
        finally:
            with self.lock:
                self._starting.discard(m)

    LIMBO_S = 30

    STALE_KINDS = ("no_project", "card_waiting_drive", "card_waiting", "ro_failed", "new_drive", "already_copied")

    def sweep_stale_alerts(self):
        """An alert whose condition no longer holds clears itself (first real offload, 2026-11-10: no_project and card_waiting_drive stayed after the project and drives were set).
        Only this Mac's own alerts, judged by this Mac's own volumes (the other Mac's rows are its business). Returns how many were cleared."""
        from . import node
        proj = self.active_project()
        with self.lock:
            cards = {v.get("name"): dict(v) for v in self.vols.values() if v.get("kind") == "card"}
            asking = {v.get("name") for v in self.vols.values() if v.get("kind") == "needs_choice"}
        me = node.slot()
        n = 0
        for a in db.q("SELECT id,kind,card_key FROM alert WHERE active=1 AND kind IN (%s)" % ",".join("?" * len(self.STALE_KINDS)), self.STALE_KINDS):
            if me >= 0 and node.slot_of(a["id"]) != me:
                continue
            v, k = cards.get(a["card_key"]), a["kind"]
            if k == "no_project":
                stale = bool(proj) or v is None
            elif k == "card_waiting_drive":
                stale = v is None or not v.get("no_target")
            elif k == "card_waiting":
                stale = v is None or not v.get("awaiting_copy")
            elif k == "ro_failed":
                stale = v is None or bool(v.get("readonly_mount"))
            elif k == "already_copied":
                stale = v is None or not v.get("already_copied")
            else:                                              # new_drive
                stale = a["card_key"] not in asking
            if stale:
                db.run("UPDATE alert SET active=0 WHERE id=? AND active=1", (a["id"],)); n += 1
        return n

    def resume_waiting_cards(self):
        """A card that sits in no state at all is never left there (first real offload, for ever).
        1. waiting_project: the card was plugged with no active project; once a project is active it starts at once (when card_start is auto and a drive is ready) or holds for setup.
        2. limbo: a card with no job, not waiting for anything and not being started (a cancelled job, a start that died) for LIMBO_S seconds is started again
           (card_start auto) or handed to the Start button (card_start ask). Never touches a card that has a live or finished job."""
        proj = self.active_project()
        ready, nt_notes = self.backup_ready(proj["id"]) if proj else ([], {})
        auto = db.get_setting("card_start", "ask") == "auto"
        now = time.time()
        go, hold, hold_nt = [], [], []
        with self.lock:
            for m, v in list(self.vols.items()):
                if v.get("kind") != "card":
                    continue
                if v.get("waiting_project"):
                    if proj:
                        v.pop("waiting_project", None)
                        (go if (auto and ready) else hold_nt if auto else hold).append(v)
                    continue
                busy = v.get("awaiting_copy") or v.get("no_target") or v.get("pending_project") or m in self._starting
                if busy or not proj or self.find_job_for(v, any_state=True):
                    v.pop("limbo_since", None)
                    continue
                t0 = v.setdefault("limbo_since", now)
                if now - t0 < self.LIMBO_S:
                    continue
                v.pop("limbo_since", None)
                last = db.one("SELECT state, reason FROM job WHERE source_uuid=? ORDER BY id DESC LIMIT 1", (v["volume_uuid"],)) if v.get("volume_uuid") else None
                by_user = bool(last and last["state"] == "cancelled" and not str(last.get("reason") or "").startswith("Nothing was copied: no backup drive"))      # a copy HE cancelled never restarts by itself: it waits for his Start
                (go if ((auto or v.get("copy_chosen")) and not by_user and ready) else hold_nt if ((auto or v.get("copy_chosen")) and not by_user) else hold).append(v)
        for v in hold_nt:
            notify.resolve("noproj:" + v["name"])
            self._hold_no_target(v, nt_notes)
        for v in hold:
            notify.resolve("noproj:" + v["name"])
            v["awaiting_copy"] = True
            v["awaiting_after_job"] = (db.one("SELECT MAX(id) m FROM job WHERE source_uuid=?", (v["volume_uuid"],))["m"] or 0) if v.get("volume_uuid") else 0
            audit.log("card_waiting", name=v["name"], mount=v["mount"], note="card with no job and no state: handed to the Start button")
        for v in go:
            notify.resolve("noproj:" + v["name"])
            audit.log("card_released", name=v["name"], mount=v["mount"], note="card waiting for a project or in no state: started now that a project is active")
            threading.Thread(target=self._safe, args=(self._run_start, v), daemon=True).start()

    def repair_phantom_jobs(self):
        """Idempotent. A job made earlier for a card with no backup drive (state 'waiting', nothing planned, nothing copied) is a phantom: it made the card look offloaded.
        It is cancelled through cancel_job (its own bookkeeping only; refuses anything with a copied file) and the card goes back to 'waiting for a backup drive'."""
        n = 0
        for j in db.q("SELECT * FROM job WHERE state IN ('waiting','queued') AND COALESCE(total_files,0)=0 ORDER BY id"):
            jid = j["id"]
            if jid in self.running or not str(j.get("reason") or "").startswith("no backup drive connected"):
                continue
            if db.one("SELECT 1 FROM job_file WHERE job_id=? LIMIT 1", (jid,)):
                continue
            ready, notes = self.backup_ready(j["project_id"])
            if ready:
                continue
            try:
                self.cancel_job(jid, "Nothing was copied: no backup drive was selected. The card waits for a backup drive.")
            except (ValueError, KeyError):
                continue
            n += 1
            notify.resolve("nodrive:%s" % jid)
            with self.lock:
                for m, v in list(self.vols.items()):
                    if v.get("kind") == "card" and ((j.get("source_uuid") and v.get("volume_uuid") == j["source_uuid"]) or (not j.get("source_uuid") and v.get("name") == j["source_name"])):
                        self._hold_no_target(v, notes)
        return n

    def prepare_drive(self, mount, confirm_card_layout=False, role_click=False):
        """Write the drive sentinel once, on the user's click, then classify the volume again. A volume that shows a camera card layout is refused unless the click says so twice."""
        import uuid
        # review sec-1/sec-2/cd-4 (2026-11-09): the caller's path is NOT trusted. Resolve it, and only a mounted volume ROOT that this hub knows (attached, or a direct child of
        # its scan root) is ever written to; the name is read from the resolved path and from the probed volume label, never from the text the caller sent.
        real = os.path.realpath(mount)
        if not guard.ismount(real):
            raise ValueError("%s is not the root of a mounted drive. Nothing was written." % (os.path.basename(real) or "That path"))
        with self.lock:
            known = {os.path.realpath(m) for m in self.vols}
        if real not in known and os.path.dirname(real) != os.path.realpath(self.volumes_dir):
            raise ValueError("%s is not a drive this app has seen. Nothing was written." % os.path.basename(real))
        nm = os.path.basename(real)
        pv = self.vols.get(mount) or self.vols.get(real) or volumes.probe(real)
        names = (nm, (pv or {}).get("name"), (pv or {}).get("volume_name"))
        why = guard.system_refusal(real, *names, uuid=(pv or {}).get("volume_uuid"))
        if why:
            raise ValueError(why)
        ii = not role_click                  # a drive he set to Ignore is changed to Backup only by the role click itself (choose_drive / _rechoose); Off limits always needs its role changed first
        if guard.excluded_name(*names, include_ignore=ii) or guard.excluded_uuid(guard.volume_uuid(real), include_ignore=ii) or guard.excluded_uuid((pv or {}).get("volume_uuid"), include_ignore=ii):
            raise ValueError("%s is set to %s: change its role in the Drives list first" % (nm, "Off limits" if guard.role_of(guard.volume_uuid(real), *names) == "off_limits" else "Ignore"))
        fam = volumes.camera_family(real)
        if (fam or volumes.read_card_id(real)) and not confirm_card_layout:
            like = (fam.split(" (")[0] if fam else "camera card"); like = like if like.lower().endswith("card") else like + " card"
            like = like[0].lower() + like[1:] if like.split()[0] in ("Sound",) else like
            raise choice.NeedsConfirm("%s has a folder layout like a %s. Nothing was written to it." % (nm, like), "confirm_card_layout", "Use it as a backup drive anyway")      # plain words only: the page shows the button, never a flag name
        if any(guard.is_drive_copy(n) for n in names if n) and not db.get_setting("drive_copy_enabled", False):
            raise ValueError("Drive copy (%s) is switched off: turn on 'drive_copy_enabled' in the settings to use it" % nm)
        tok = "2T5-DRIVE-" + uuid.uuid4().hex[:12]
        volumes.prepare_drive(real, tok)
        audit.log("drive_prepared", mount=real, token=tok)
        key = mount if mount in self.vols else real
        self.ignore.pop(key, None)
        pv = self.vols.get(key) or volumes.probe(real)
        if pv:
            choice.remember(pv, "target", "prepared")           # Prepare is the user's own click: that is the answer
        self.ignore.pop(key, None)
        self._attach(key)

    def mark_card(self, mount):
        """The user says an unclassified volume is a card."""
        v = self.vols.get(mount)
        if not v:                                                  # 2026-11-08 (backend review): this used to return quietly and the page said "Treating it as a card"
            raise ValueError("%s is not attached (any more): nothing was marked. Plug it in and try again." % (os.path.basename(str(mount).rstrip("/")) or "that volume"))
        if v and (guard.system_volume_name(v.get("name")) or guard.excluded_name(v.get("name")) or guard.sentinel_of(mount) or guard.system_sentinel(mount)
                  or guard.never_card_reason(mount, v.get("name"), v.get("volume_name"))):
            raise ValueError("%s is a system or drive volume: it can never be a card. If it is a backup drive, set its role to Backup drive in the Drives tab." % v.get("name"))
        if v:
            v["kind"] = "card"; v["family"] = "marked by you"
            audit.log("marked_card", mount=mount)
            self._on_card(v)

    def drive_roles(self, drive_id):
        return db.q("SELECT a.role, p.id project_id, p.name project FROM drive_assign a JOIN project p ON p.id=a.project_id WHERE a.drive_id=?", (drive_id,))

    # ---- mount events ----------------------------------------------------
    def _attach(self, mount):
        _poke_unmounted()
        if self.ignore.get(mount, 0) > time.time():
            return
        if self.format_held(mount):
            return
        if guard.excluded_name(os.path.basename(mount.rstrip("/"))):
            nm0 = os.path.basename(mount.rstrip("/"))
            role0 = guard.role_of(None, nm0)
            if role0 == "off_limits":                              # off limits: ONE quiet line, never read, never listed, never probed
                notify.alert("excluded_plugged", "%s was plugged in and is ignored: off limits, as set in the app. It is not read or touched." % guard.base_name(nm0),
                             card_key=nm0, level="info", dedupe="excluded:%s" % guard.base_name(nm0), telegram=False)
            with self.lock:                                   # an Ignore / Off limits drive set by name: not probed, not classified, never read or written
                self.vols[mount] = {"name": os.path.basename(mount), "mount": mount, "kind": "system", "why": "you set this drive to %s" % ("Off limits" if role0 == "off_limits" else "Ignore"), "role": role0, "seen": db.now()}
            self._note_silent({"name": nm0, "mount": mount})
            return
        v = volumes.probe(mount)
        for _ in range(20):                                        # a volume that has JUST mounted shows in the volumes folder before `diskutil info` knows it (a FAT32 / MBR card, a loaded Mac): probe says nothing, and the watcher
            if v or not os.path.isdir(mount):                      # never offers the same mount again, so a silent return here left the card unseen until it was replugged. Ask again for up to 10 s.
                break
            time.sleep(0.5)
            if self.ignore.get(mount, 0) > time.time() or self.format_held(mount):
                return
            v = volumes.probe(mount)
        if not v:
            return
        if self.format_held(mount, v):                            # the new volume of a drive that was just formatted: the format code attaches it itself, after its checks
            return
        kind, why = volumes.classify(v)
        prev = self.vols.get(mount) or {}
        v.update(kind=kind, why=why, seen=(prev.get("seen") if prev.get("kind") == "needs_choice" and prev.get("seen") else db.now()))
        with self.lock:
            self.vols[mount] = v
        if kind == "system":
            if self.is_silent_system(v):
                self._note_silent(v)
            return
        silent = self.is_silent_system(v)                           # a system / excluded / Drive-copy volume is never asked about (post-deploy 2026-11-09): no pending row, no alert, no modal
        if db.get_setting("drive_ask", True) and not silent:
            kind = self._gate(v, mount, kind, why)
            if kind is None:
                return
        if silent and kind not in ("drive", "card"):
            return                                                  # e.g. the Drive-copy volume, unprepared and switched on: reachable for Prepare, but no "unknown drive" alert
        if kind == "drive":
            row = self.register_drive(v)
            v["drive_id"] = row["id"]
            audit.log("drive_attached", drive=row["name"], serial=v.get("hw_serial"), mount=mount)
            self._drive_ready(v, row)
        elif kind == "card":
            audit.log("card_attached", name=v["name"], uuid=v.get("volume_uuid"), serial=v.get("hw_serial"), mount=mount)
            self._on_card(v, start=not v.get("card_hold"))
        else:
            notify.alert("unclassified", "%s is an unknown drive: not a camera or recorder card, not a prepared backup drive. Nothing was done to it. "
                         "If it is a card, mark it as one; to use it as a backup drive, Prepare it on the page." % v["name"], card_key=v["name"], level="info", dedupe="unclass:" + (v.get("volume_uuid") or v["name"]), telegram=False)

    # ---- ask once (dit/choice.py) -----------------------------------------------------------------------------------------------------
    @staticmethod
    def is_silent_system(v):
        """The volume is on the system list, the excluded list or is the Drive-copy volume (by any of its names, the normalised match, or an excluded UUID): never asked about."""
        return guard.silent_system(v.get("name"), v.get("volume_name"), os.path.basename((v.get("mount") or "").rstrip("/")), uuid=v.get("volume_uuid"))

    def _note_silent(self, v):
        """A volume was silenced (no prompt, no alert): ONE audit line and ONE log line per mount, so a real card that carries a system-looking label is findable afterwards (review dp-4).
        Reads nothing from the volume: names and the already-known UUID only. No extra probe, no listing, no remount."""
        why = guard.silent_why(v.get("name"), v.get("volume_name"), os.path.basename((v.get("mount") or "").rstrip("/")), uuid=v.get("volume_uuid"))
        if not why:
            return
        key = v.get("mount")
        with self.lock:
            if key in self._silenced:
                return
            self._silenced.add(key)
        name = guard.base_name(v.get("name") or os.path.basename((key or "").rstrip("/")))
        audit.log("silent_system", volume=name, why=why, mount=key)
        log.info("silent_system volume=%s why=%s", name, why)

    def reattach_drive_copy(self, enabled):
        """The Drive-copy lock was switched (door verbs drive_copy.unlock / lock). Unlock: every mounted Drive-copy volume is looked at again (_attach), so Prepare / role D become
        reachable without a re-plug. Lock: the volume is set to kind 'system' in memory ONLY, with no re-probe and no read of the volume. Returns the mounts touched."""
        with self.lock:
            mounts = [m for m, v in self.vols.items() if any(guard.is_drive_copy(n) for n in (v.get("name"), v.get("volume_name"), os.path.basename(m.rstrip("/"))) if n)]
        for m in mounts:
            if enabled:
                self.ignore.pop(m, None)
                self._safe(self._attach, m)
            else:
                with self.lock:
                    v = self.vols.get(m)
                    if v is not None:
                        v.update(kind="system", why="Drive-copy volume while Drive copy is switched off: never a card or a backup drive, ignored without asking")
        return mounts

    def system_ignored(self):
        """Names of the plugged-in system drives the app is ignoring (for the one quiet line in Setup -> Drives). Display only."""
        with self.lock:
            return sorted({("Drive copy (off)" if guard.is_drive_copy(v.get("name") or os.path.basename(m.rstrip("/"))) else guard.base_name(v.get("name") or os.path.basename(m.rstrip("/")))) for m, v in self.vols.items()
                           if v.get("kind") == "system" and self.is_silent_system({**v, "mount": m})})

    def _gate(self, v, mount, kind, why):
        """First sight of a volume on this Mac asks the user; a remembered one follows its answer. Returns the kind to carry on with, or None when it is handled here.
        Nothing is remounted, no job is made and nothing is written to the volume on this path."""
        row = choice.find(v)
        v["drive_key"] = row["drive_key"] if row else choice.make_key(v)
        if row is None:
            sug, sw = choice.suggest(v, kind, why)
            note = self.format_notes.pop((v.get("volume_name") or v.get("name") or "").lower(), None)
            if note:
                sug, sw = None, "%s. It is empty: choose Backup drive to use it again, or Ignore. %s" % (note, sw or "")       # never silently asked about as a card
            v.update(kind="needs_choice", suggestion=sug, sug_why=sw, was_kind=kind)
            audit.log("drive_needs_choice", name=v["name"], key=v["drive_key"], suggestion=sug, mount=mount)
            if sug == "card":                                  # only camera media is announced; any other drive just waits for its role in the Drives tab and Cards and drives
                aid = notify.alert("new_drive", "New camera card: %s. Choose Copy this card, or what else it is. Nothing has been done to it." % v["name"],
                                   card_key=v["name"], level="info", dedupe="newdrive:" + v["drive_key"], telegram=False)
                if aid:
                    choice.macos_notify(v["name"])
            return None
        choice.touch(row, v)
        notify.resolve("newdrive:" + v["drive_key"])
        if row["role"] == "off_limits":
            v.update(kind="system", why="you set this drive to Off limits", role="off_limits")
            return None
        if row["role"] == "ignore":
            v.update(kind="ignored", why="you chose to ignore this drive")
            return None
        if kind == "drive":
            return "drive"                                         # a prepared backup drive keeps its sentinel's meaning
        if row["role"] == "target":
            v.update(kind="unclassified", why="remembered as a backup drive, but it is not prepared: Prepare it to use it")
            return None
        blocked = choice.card_blocked(v)
        if blocked:
            v.update(kind="unclassified", why="remembered as a card, but %s: it can never be a card" % blocked)
            return None
        v.update(kind="card", family=v.get("family") or row.get("family") or "chosen by you")
        v["card_hold"] = db.get_setting("card_start", "ask") != "auto"
        return "card"

    def pending_drives(self):
        """What waits for a click: drives never seen here (needs_choice) and remembered cards waiting for Copy (kind 'start', card_start = ask)."""
        with self.lock:
            out = [choice.pending_item(v) for v in self.vols.values() if v.get("kind") == "needs_choice" and not self.is_silent_system(v)]      # belt and braces: a system volume never waits for a choice
            for v in self.vols.values():
                if v.get("kind") == "card" and self.card_awaiting(v) and v.get("drive_key") and not v.get("copy_chosen"):      # copy_chosen: he already answered "Copy this card"; Start is on the Offload page
                    it = choice.pending_item(v)
                    cam = db.one("SELECT cam.label FROM card c JOIN camera cam ON cam.id=c.camera_id WHERE c.volume_uuid=? ORDER BY c.id DESC LIMIT 1", (v.get("volume_uuid"),)) if v.get("volume_uuid") else None
                    it.update(kind="start", suggestion="card", why="A remembered camera card. Nothing is copied until you click.", camera=cam["label"] if cam else None)
                    out.append(it)
            return sorted(out, key=lambda x: x.get("seen_at") or "")

    def _pending_by_key(self, key):
        with self.lock:
            for m, v in self.vols.items():
                if v.get("drive_key") == key and v.get("kind") == "needs_choice":
                    return v
        raise KeyError("no drive waiting for a choice with key %s (unplugged, or already answered)" % key)

    def choose_drive(self, key, role, project_id=None, copy=None, confirm_card_layout=False, confirm_leave_off_limits=False):
        """The user's one click on a drive that has never been seen on this Mac. card = copy it now; target = Prepare it (writes the drive marker) and,
        with project_id + copy 'A'/'B', assign it; ignore = never touched again."""
        if role not in choice.ROLES:
            raise ValueError("role is card, target or ignore")
        try:
            v = self._pending_by_key(key)
        except KeyError:
            return self._rechoose(key, role, confirm_card_layout, confirm_leave_off_limits)  # not waiting: the same call changes the role of a remembered drive
        mount = v["mount"]
        if role == "card":
            why = choice.card_blocked(v)
            if why:
                raise ValueError("%s can never be a card: %s. Choose Backup drive or Ignore instead." % (v["name"], why))
            choice.remember(v, "card")
            notify.resolve("newdrive:" + key)
            v.update(kind="card", family=v.get("family") or "chosen by you", card_hold=True, copy_chosen=True)
            audit.log("drive_chosen", name=v["name"], key=key, role="card", mount=mount)
            # 2026-11-10 (fix/newdrive-copy-flow): the answer "this is a camera card" is remembered and the card is protected, but NOTHING is copied until the explicit Start on the Offload page
            # The card waits there (awaiting_copy); copy_chosen keeps it out of the New drive popup.
            threading.Thread(target=self._safe, args=(self._on_card, v, False, True), daemon=True).start()
            proj = self.active_project()
            return {"ok": True, "role": "card", "copying": False, "next": "offload", "card_key": key, "mount": mount, "project": bool(proj), "project_name": proj["name"] if proj else None}
        if role in ("ignore", "off_limits"):
            choice.remember(v, role)
            notify.resolve("newdrive:" + key)
            v.update(kind="ignored" if role == "ignore" else "system", why="you chose to ignore this drive" if role == "ignore" else "you set this drive to Off limits", role=role)
            audit.log("drive_chosen", name=v["name"], key=key, role=role, mount=mount)
            return {"ok": True, "role": role}
        if copy and copy not in ("A", "B"):
            raise ValueError("copy is A or B")
        if project_id and not copy:
            raise ValueError("which copy: A or B?")
        existed = choice.find(v)
        self.prepare_drive(mount, confirm_card_layout, role_click=True)             # raises (and writes nothing) for an excluded volume, a card layout or the locked Drive copy; remembers 'target'
        notify.resolve("newdrive:" + key)
        nv = self.vols.get(mount) or {}
        audit.log("drive_chosen", name=v["name"], key=key, role="target", mount=mount, was_remembered=bool(existed))
        out = {"ok": True, "role": "target", "drive_id": nv.get("drive_id"), "next": "assign"}
        if project_id and copy and nv.get("drive_id"):
            from . import projects                                 # projects imports this module
            projects.assign_drive(nv["drive_id"], int(project_id), copy)
            self.reconcile_jobs()
            out["next"] = None; out["assigned"] = copy
        return out

    def _rechoose(self, key, role, confirm_card_layout=False, confirm_leave_off_limits=False):
        """Setup -> Drives: change a remembered answer. Plugged in: it applies at once (target = Prepare, on this click; card/ignore = the drive is looked at again, a card is protected
        and then waits for Copy or starts, per card_start). Not plugged in: it applies at the next plug-in."""
        if role not in choice.ROLES:
            raise ValueError("role is card, target, ignore or off_limits")
        adopt = None
        if str(key).startswith("d:"):                           # a drive that has only an old drive-table row and no answer yet (listed in the Drives tab as "choose", maybe not plugged in): its role is his to set too
            drow = db.one("SELECT * FROM drive WHERE id=?", (int(key[2:]) if key[2:].isdigit() else -1,))
            if not drow:
                raise KeyError("no drive with key %s is waiting or remembered" % key)
            nk = choice.make_key({"volume_uuid": drow["volume_uuid"], "hw_serial": drow.get("hw_serial"), "name": drow["name"], "capacity": drow.get("capacity")})
            row = db.one("SELECT * FROM drive_choice WHERE drive_key=?", (nk,))
            if not row:
                adopt = dict(drive_key=nk, role="target", name=drow["name"], serial=drow.get("hw_serial"), volume_uuid=drow["volume_uuid"], size=drow.get("capacity"))
                row = dict(adopt, fs=None, family=None)
            key = nk
        else:
            row = db.one("SELECT * FROM drive_choice WHERE drive_key=?", (key,))
        if not row:
            raise KeyError("no drive with key %s is waiting or remembered" % key)
        with self.lock:
            vm = [(m, v) for m, v in self.vols.items() if v.get("drive_key") == key]
            if not vm and row.get("name"):                      # a drive set by name (Ignore / Off limits) is held as a quiet 'system' entry that has no key yet
                vm = [(m, v) for m, v in self.vols.items() if v.get("kind") == "system" and v.get("role") and guard._norm(v.get("name")) == guard._norm(row["name"])]
        m, v = vm[0] if vm else (None, None)
        if role == "card":
            why = choice.card_blocked(v) if v else choice.name_blocked(row["name"])
            if why:
                raise ValueError("%s can never be a card: %s. Choose Backup drive or Ignore instead." % (row["name"], why))
        if role == "target" and row.get("role") == "off_limits":      # leaving Off limits for Backup in one go: his explicit second step (the page's button), then Ignore first (nothing read), then the normal Backup path
            if not confirm_leave_off_limits:
                raise choice.NeedsConfirm("%s is set to Off limits, so the app never reads it. Using it as a backup drive lets the app read it and write the backup marker to it." % row["name"],
                                          "confirm_leave_off_limits", "Allow it and use it as a backup drive")
            choice.set_role(key, "ignore")
            row = dict(row, role="ignore")
        sysmsg = guard.system_refusal(m if v else None, row["name"], (v or {}).get("name"), (v or {}).get("volume_name"), uuid=row.get("volume_uuid") or (v or {}).get("volume_uuid")) if role == "target" else None
        if sysmsg:
            raise ValueError(sysmsg)       # off limits (change that first), this Mac's own disk, or the locked Drive copy
        if role == "target" and v is not None and v.get("kind") != "drive":
            self.prepare_drive(m, confirm_card_layout, role_click=True)             # raises (nothing written) for an excluded volume, a card layout or the locked Drive copy
        if adopt:
            db.run("INSERT INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (adopt["drive_key"], "target", adopt["name"], adopt["serial"], adopt["volume_uuid"], adopt["size"], None, None, "user", db.now(), None))
        choice.set_role(key, role)
        applied = False
        if v is not None and role != "target":
            self.ignore.pop(m, None)
            threading.Thread(target=self._safe, args=(self._attach, m), daemon=True).start(); applied = True
        elif v is not None:
            applied = True
        return {"ok": True, "role": role, "was": row["role"], "applied": applied, "needs_prepare": role == "target" and v is None}

    def copying(self):
        """Job ids that are really copying, verifying or sealing: `running` without the jobs that are only finishing thumbnails, metadata and reports.
        The card is free and a take-over is allowed for those; a destination drive is still in use (reports are written to it)."""
        return [j for j in list(self.running) if j not in self.post_phase]

    def copy_card(self, key, mount=None):
        """The 'Start offload' / 'Copy this card' button for a card that is waiting. Two cards that share a reader serial and a label share a key:
        `mount` picks one; without it the card still waiting for its click is taken, so a second click starts the second card (stranger-drives-player-02)."""
        with self.lock:
            vs = [v for v in self.vols.values() if (v.get("drive_key") or choice.make_key(v)) == key and v.get("kind") == "card"]
            if mount:
                vs = [v for v in vs if v.get("mount") == mount]
            if not vs:
                raise KeyError("no remembered card with key %s is plugged in" % key)
            waiting = [v for v in vs if v.get("awaiting_copy") or v.get("waiting_project") or v.get("no_target")]
            v = (waiting or vs)[0]
            if not rolemod.may_offload():
                raise ValueError("This Mac is not the primary (role: %s), so it cannot start a copy. Plug the card into the primary Mac." % rolemod.role())
            if not self.active_project():
                raise ValueError("No project is set. Pick or create the project below first, then press Start offload. Nothing was copied.")
            if not self.find_job_for(v):
                g = dupcard.check(self.active_project()["id"], v)
                if g and g["kind"] == "already":                    # warn and STOP, server side, whatever the page shows. "Copy again" (with a reason) is the only way past.
                    self._stop_already(v, g, "click")
                    raise ValueError(g["text"])
                ready, nt_notes = self.backup_ready(self.active_project()["id"])
                if not ready:
                    raise ValueError(self.NO_DRIVE_MSG)             # refused in place; the card keeps waiting; no job is created
            was_waiting = self.card_awaiting(v) or bool(v.get("waiting_project") or v.get("no_target"))   # read BEFORE the flags are taken: afterwards it is always False (a click on a truly waiting card must always start it)
            v.pop("awaiting_copy", None)                           # taken now, so the next click for the same key finds the other card
            v.pop("waiting_project", None)
            v.pop("no_target", None)
        audit.log("card_copy_clicked", name=v["name"], key=key)
        if not was_waiting and self.find_job_for(v):
            return {"ok": True, "already": True}            # already copying: a second click must not start a second job
        threading.Thread(target=self._safe, args=(self._run_start, v), daemon=True).start()
        return {"ok": True}

    def forget_drive(self, key):
        r = choice.forget(key)
        notify.resolve("newdrive:" + key)
        return {"ok": True, "forgot": r["name"], "asks_again": "next time it is plugged in"}

    def _detach(self, mount):
        _poke_unmounted()
        if self.ignore.get(mount, 0) > time.time():
            return
        if self.format_held(mount):                                 # a drive that is being formatted (or probed for it) is not "unplugged"
            return
        v = self.vols.pop(mount, None)
        if not v:
            return
        self.boot_mounts.discard(mount)                             # unplugged: a new plug-in is a new card event, not something that was already there at start-up
        if v.get("drive_key"):
            notify.resolve("newdrive:" + v["drive_key"]); notify.resolve("cardwait:" + v["drive_key"])
        audit.log("detached", name=v["name"], kind=v.get("kind"), mount=mount)
        for jid, r in list(self.running.items()):
            j = db.one("SELECT * FROM job WHERE id=?", (jid,))
            if j and j.get("source_path") == mount:
                notify.alert("card_removed", "The card was removed while copying. Plug it back in: the copy resumes by itself and only unfinished files are redone.",
                             card_key=self.job_view_key(jid), level="warn", dedupe="cardgone:%s" % jid, job_id=jid)

    def _drive_ready(self, v, row):
        roles = self.drive_roles(row["id"])
        proj = self.active_project()
        mine = [r for r in roles if proj and r["project_id"] == proj["id"]]
        if roles and not mine and proj:
            notify.alert("drive_other_project", "%s belongs to %s, not to the active project %s. It will not be used." % (row["name"], roles[0]["project"], proj["name"]),
                         card_key=row["name"], level="info", dedupe="otherproj:%s:%s" % (row["id"], proj["id"]), telegram=False)
        for r in roles:
            notify.resolve("drivemissing:%s:%s" % (r["project_id"], r["role"]))
        threading.Thread(target=self._safe, args=(self.spot_check, row, v), daemon=True).start()
        self._free_alert(v, row)
        self.reconcile_jobs()

    def _free_alert(self, v, row):
        free_gb = guard.free_bytes(v["mount"]) / 1e9
        if free_gb < float(db.get_setting("warn_free_gb", 15)):
            notify.alert("disk_nearly_full", "%s has only %.0f GB free." % (row["name"], free_gb), card_key=row["name"], level="warn",
                         dedupe="lowspace:%s:%d" % (row["id"], int(free_gb // 5)))

    def low_space_check(self):
        import shutil
        u = shutil.disk_usage(config.DATA)
        pct = u.free / u.total if u.total else 1
        if u.free / 1e9 < float(db.get_setting("warn_free_gb", 15)) or pct < 0.10:
            notify.alert("internal_low", "This Mac's internal disk has %.0f GB free; the job journal and reports live there." % (u.free / 1e9),
                         card_key="internal disk", level="warn", dedupe="internal-low:%d" % int(u.free / 1e9 // 5))
        for m, v in list(self.vols.items()):
            if v.get("kind") == "drive" and v.get("drive_id"):
                self._free_alert(v, db.one("SELECT * FROM drive WHERE id=?", (v["drive_id"],)))

    # ---- the card --------------------------------------------------------
    def match_roster(self, v, project_id):
        tok = volumes.read_card_id(v["mount"])
        cards = db.q("SELECT * FROM card WHERE project_id=?", (project_id,))
        for c in cards:
            if tok and c["id_token"] == tok:
                return c, "card id file"
        for c in cards:
            if v.get("volume_uuid") and c["volume_uuid"] == v["volume_uuid"]:
                return c, "volume UUID"
        for c in cards:
            # A reader serial is the READER's, not the card's: two different cards in one reader share it. A card with a different volume UUID is a reformatted or another card
            # (a new card and a new roll), whatever it is called.
            if c["volume_uuid"] and v.get("volume_uuid") and c["volume_uuid"] != v["volume_uuid"]:
                continue
            if v.get("hw_serial") and c["serial"] == v["hw_serial"] and base_name(c["volume_name"]) == base_name(v["name"]):
                return c, "reader serial + volume name"
        for c in cards:                       # registered by hand with only a label: the weakest tier. A NAME ALONE never decides: _on_card keeps this match only when the card's own files name the same camera.
            if not (c["volume_uuid"] or c["serial"] or c["id_token"]) and c["volume_name"] and base_name(c["volume_name"]) == base_name(v["name"]):
                return c, "volume name (registered by label only)"
        return None, None

    def source_is_job_card(self, job, need_known=True):
        """The job's source path is a directory AND the volume mounted there is the card this job was made for (volume UUID compared when both are known)."""
        sp = job.get("source_path")
        if not (sp and os.path.isdir(sp)):
            return False
        v = self.vols.get(sp)
        if v is None:
            return not need_known
        if job.get("source_uuid") and v.get("volume_uuid") and job["source_uuid"] != v["volume_uuid"]:
            return False
        return True

    def card_unseen(self, job):
        """Files on this job's card (when it is mounted and really is the job's card) that the job has never seen. Any job state: a card is rescanned before a job settles."""
        if not job or not self.source_is_job_card(job):
            return []
        try:
            if job.get("state") in ("done", "one_copy", "attention", "mhl_error") or job.get("finished"):      # a settled job: a file with the SAME NAME but another size or time is just as unsafe as a new one (a card formatted and shot again)
                try:
                    ch = engine.card_changes(job["id"], job["source_path"], with_files=True)           # ONE walk of the card gives both lists (a slow reader or 100k files made two walks hurt)
                except (engine.ListUnfinished, engine.SourceLost):
                    ch = None                                                                          # too big or lost mid-walk: names only, as before
                if ch is not None:
                    out = engine.card_unseen_files(job["id"], job["source_path"], files=ch["files"])
                    return out + [r for r in ch["changed"] if r not in out]
            return engine.card_unseen_files(job["id"], job["source_path"])
        except OSError:
            return []

    def card_awaiting(self, v):
        """True while a remembered card truly waits for its Copy click. A card whose copy has already started (or finished) after it was held is no longer waiting,
        so a restart never leaves a stale 'Nothing has been copied yet' prompt over a verified card (review ux-shoot-day-01)."""
        if not v.get("awaiting_copy"):
            return False
        u = v.get("volume_uuid")
        if u:
            m = db.one("SELECT MAX(id) m FROM job WHERE source_uuid=?", (u,))["m"] or 0
            if m > (v.get("awaiting_after_job") or 0):
                v.pop("awaiting_copy", None)
                return False
        return True

    def find_job_for(self, v, any_state=False):
        states = "SELECT * FROM job WHERE state IN ('running','paused','waiting','blocked','one_copy','attention','mhl_error','queued') ORDER BY id DESC"      # 'running' too: a job whose card was just pulled is still "running" for a moment, and the card coming back must not start a second job for it
        if any_state:                                               # every job this card ever had, finished ones included (a restart must not offload an already-copied card again)
            states = "SELECT * FROM job WHERE state NOT IN ('cancelled') ORDER BY id DESC"
        for j in db.q(states):
            if j["source_uuid"] and v.get("volume_uuid"):
                if j["source_uuid"] == v["volume_uuid"]:
                    return j                                        # the volume UUID is authoritative, whatever macOS calls the mount
                continue
            if base_name(j["source_name"]) == base_name(v["name"]) and j["source_serial"] and j["source_serial"] == v.get("hw_serial"):      # a name alone (no UUID, no serial on either side) is never the same card
                return j
        return None

    def _on_card(self, v, start=True, explicit=False):
        try:
            return self._on_card_run(v, start, explicit)
        finally:
            vv = self.vols.get(v.get("mount")) if isinstance(v, dict) else None
            if isinstance(vv, dict):
                vv.pop("pending_project", None)               # whatever happened above (a hostile file, an error): the card is never left "Identifying" for good

    def _on_card_run(self, v, start=True, explicit=False):
        """A card the user has said is a card. start=False (card_start 'ask'): protect it (read-only remount, at INSERT, so macOS adds nothing to it) and wait for 'Copy this card';
        no job, no copy. A card already mounted when the server started is not touched at all until the user clicks Copy."""
        booted_done = None
        again = bool(v.pop("copy_again_ok", None))                 # set by copy_again (a typed reason) or by the phone's Start over (an automatic reason, owner switch on): the only ways past the already-copied stop
        again_reason = v.pop("copy_again_reason", None) if again else None
        engine.forget_listing(v["mount"])            # a card that is (re)plugged is walked afresh: a kept walk of an earlier plug of this mount point is never reused (forget_listing had no caller)
        if v["mount"] in self.boot_mounts and not explicit and not v.get("readonly_mount"):
            booted_done = self.find_job_for(v, any_state=True)       # a job of ANY state, finished ones included
        if v["mount"] in self.boot_mounts and not v.get("readonly_mount") and (booted_done or self.find_job_for(v)):
            audit.log("remount_skipped", mount=v["mount"], note="mounted before the server started and a job for it exists: left as it is")      # a restart never disturbs a mounted volume mid-job
        elif not start and v["mount"] in self.boot_mounts:
            audit.log("remount_skipped", mount=v["mount"], note="mounted before the server started and waiting for Copy: left as it is")
        elif db.get_setting("ro_remount", True) and not v.get("readonly_mount"):
            self.ignore[v["mount"]] = time.time() + 60
            ok, note = volumes.remount_readonly(v)
            audit.log("remount_readonly", mount=v["mount"], ok=ok, note=note)
            time.sleep(0.5)
            self.ignore[v["mount"]] = time.time() + 4         # swallow the unmount/mount churn we just caused, nothing longer
            nv = volumes.probe(v["mount"]) or v
            nv.update(kind="card", why=v.get("why"), seen=db.now(), family=v.get("family"), ro_note=note, ro_ok=ok, drive_key=v.get("drive_key"), card_hold=v.get("card_hold"), copy_chosen=v.get("copy_chosen"))
            v = nv
            self.vols[v["mount"]] = v
            if not ok:
                notify.alert("ro_failed", "Could not make %s read-only (%s). The copy still opens it read-only; macOS may add hidden index files to the card." % (v["name"], note),
                             card_key=v["name"], level="info", dedupe="rofail:%s" % v["name"], telegram=False)
        if not start and v["mount"] in self.boot_mounts and self.find_job_for(v):
            start = True                                    # still mounted from before a restart and its copy is already open: the Copy click was given; never hold it again (review ux-shoot-day-01)
        try:                                                  # a finished job for this card: list it ONCE for the "Cleared to format" sentence (never per poll)
            fj = self.find_job_for(v, any_state=True)
            if fj and fj["state"] in ("done", "one_copy", "attention") and fj.get("source_path") and not v.get("recheck"):
                from . import clearance
                threading.Thread(target=clearance.plug_check, args=(self, self.vols.get(v["mount"], v), fj["id"]), daemon=True, name="dit-plug-check").start()
        except Exception:
            log.exception("plug check")
        if again:
            v.pop("already_copied", None)
            v["copy_again_reason"] = again_reason
        elif self._already_stop(v):                       # an already copied and verified card is never offered or started again by ANY path (click, auto start, restart, limbo, door)
            return
        if not start:
            v["awaiting_copy"] = True
            v["awaiting_after_job"] = (db.one("SELECT MAX(id) m FROM job WHERE source_uuid=?", (v["volume_uuid"],))["m"] or 0) if v.get("volume_uuid") else 0
            self.vols[v["mount"]] = v
            audit.log("card_waiting", name=v["name"], mount=v["mount"], note="remembered card, card_start is ask: nothing copied until 'Copy this card'")
            notify.alert("card_waiting", "%s is a remembered card. Nothing is copied until you press Copy this card (Setup lets you switch to starting by itself)." % v["name"],
                         card_key=v["name"], level="info", dedupe="cardwait:%s" % v.get("drive_key"), telegram=False)      # a remembered card waiting for the press is a choice for the DIT, not an error
            return
        if booted_done and not self.find_job_for(v):
            v["awaiting_copy"] = True                              # already offloaded before the restart and still plugged in: no new job by itself, only an explicit 'Copy this card'
            self.vols[v["mount"]] = v
            audit.log("card_waiting", name=v["name"], mount=v["mount"], note="mounted before the server started and already has a finished job: nothing copied until 'Copy this card'")
            return
        v.pop("awaiting_copy", None); v.pop("card_hold", None); v.pop("copy_chosen", None)
        if v.get("drive_key"):
            notify.resolve("cardwait:%s" % v["drive_key"])
        if not rolemod.may_offload():                  # fenced / not primary: the card is protected (read-only) but no copy starts here
            notify.alert("not_primary", "%s was plugged in, but this machine is not the primary (role: %s). Nothing was copied. Plug it into the primary." % (v["name"], rolemod.role()),
                         card_key=v["name"], level="warn", dedupe="notprimary:%s" % (v.get("volume_uuid") or v["name"]))
            return
        old = self.find_job_for(v)
        if old:
            db.run("UPDATE job SET source_path=? WHERE id=?", (v["mount"], old["id"]))
            audit.log("card_returned", job=old["id"])
            notify.resolve("cardgone:%s" % old["id"])
            with self.lock:
                if old["id"] in self.running:
                    self.card_back_while_running.add(old["id"])       # the job is still finishing (thumbnails, reports): schedule() below does nothing, so _run_job looks again when it ends
            self.schedule(old["id"])
            return
        proj = self.active_project()
        if not proj:
            v["waiting_project"] = True                    # 2026-11-10 (first real offload): the card was left in no state at all here, so choosing the project later never started it ("Identifying" for ever)
            self.vols[v["mount"]] = v
            notify.alert("no_project", "A card (%s) was plugged in but no project is active. Pick or create the project on the page; the card will start by itself."
                         % v["name"], card_key=v["name"], level="warn", dedupe="noproj:" + v["name"])
            return
        v.pop("waiting_project", None)
        notify.resolve("noproj:" + v["name"])              # the condition no longer holds: the alert clears itself
        ready, nt_notes = self.backup_ready(proj["id"])
        if not ready:                                   # no backup drive chosen / connected: NO job, nothing copied; the card waits and the Card ready panel lets him choose the drives
            self._hold_no_target(v, nt_notes)
            return
        self.vols[v["mount"]]["pending_project"] = True
        ev = ident.read_evidence(v["mount"])
        cameras = db.q("SELECT * FROM camera WHERE project_id=?", (proj["id"],))
        card, how = self.match_roster(v, proj["id"])
        v.pop("name_hint", None)
        if card is not None and (how or "").startswith("volume name"):       # "do not get mixed by folder names": a label alone is not proof. Kept only when the card's own files name the same camera.
            d0 = ident.decide(ev, cameras, None)
            if not (d0["action"] == "start" and d0["camera"]):       # files that name a camera (the same: they agree; another: the old conflict question) keep the match; files that name none drop it
                v["name_hint"] = card["card_label"]
                card, how = None, None
        dec = ident.decide(ev, cameras, card["camera_id"] if card else None)
        auto = None
        if card is None and dec["action"] == "ask" and self.auto_camera_ok(cameras, dec.get("detected")):         # the card's own files name the camera with confidence and the project has none of that model: add it
            try:
                cam_new = self.add_detected_camera(proj["id"], dec["detected"])
                auto = {"camera_id": cam_new["id"], "camera": cam_new["label"], "label": dec["detected"]["label"], "how": "added", "basis": dec["detected"]["basis"][:2]}
                dec = {"action": "start", "camera": cam_new, "level": "auto-added", "reason": "%s was added to the project as %s from the card's own files" % (dec["detected"]["label"], cam_new["label"])}
            except Exception:
                log.exception("auto camera")
        if card is None and dec["action"] == "start" and dec["camera"]:
            cam = dec["camera"]
            label = "auto-" + (v.get("volume_uuid") or v["name"])[-6:]
            cid = db.run("INSERT INTO card(project_id,camera_id,operator,card_label,serial,capacity,volume_uuid,volume_name,created) VALUES(?,?,?,?,?,?,?,?,?)",
                         (proj["id"], cam["id"], cam.get("operator"), label, v.get("hw_serial"), v.get("capacity"), v.get("volume_uuid"), v["name"], db.now()))
            card = db.one("SELECT * FROM card WHERE id=?", (cid,))
            how = "files: " + dec["reason"]
        resolved = dec["action"] == "start" and (card is not None)
        if not resolved and v.get("name_hint"):
            dec = dict(dec, reason=dec["reason"] + "; a card called %s is registered, but a name alone is not proof. Choose the camera yourself." % v["name_hint"])
        cam_row = dec["camera"] if resolved else None
        if resolved and card and card.get("camera_id") and (not cam_row or cam_row["id"] != card["camera_id"]):
            cam_row = db.one("SELECT * FROM camera WHERE id=?", (card["camera_id"],))
        day = self.active_day(proj)
        jid = self.create_job(proj, day, v, card if resolved else None, cam_row if resolved else None, ev, dec, how, resolved)
        v.pop("copy_again_reason", None); v.pop("_partial_of", None)
        if auto and resolved:
            self.note_auto_camera(jid, auto, card)
        self.vols[v["mount"]].pop("pending_project", None)
        if not resolved:
            notify.alert("unresolved_identity", "Copying anyway into _UNRESOLVED: %s. Choose the camera on the page to file it (no re-copy)." % dec["reason"],
                         card_key=self.job_view_key(jid), level="warn", dedupe="unres:%s" % jid, job_id=jid)
        self.schedule(jid)

    # ---- already copied: warn and stop --------------------------------------------------------------------------------------
    def _already_stop(self, v):
        """True when the card `v` was already offloaded and verified in the ACTIVE project and nothing was asked for by 'Copy again': the card is held with the warning
        (v['already_copied']), no job is made, nothing is read or copied. A card with an OPEN job (a re-plug while it finishes) is resumed, not stopped. A card with new
        files beyond an earlier offload carries v['_partial_of'] and continues: only the new files are copied, as the next roll."""
        v.pop("_partial_of", None)
        proj = self.active_project()
        if not proj or self.find_job_for(v):
            v.pop("already_copied", None)
            return False
        g = dupcard.check(proj["id"], v)
        if g and g["kind"] == "new_files":
            v["_partial_of"] = g
            v.pop("already_copied", None)
            return False
        if not g:
            v.pop("already_copied", None)
            return False
        self._stop_already(v, g, "plug")
        return True

    def _stop_already(self, v, g, how):
        first = (v.get("already_copied") or {}).get("job_id") != g["job_id"]
        v["already_copied"] = g
        for k in ("awaiting_copy", "waiting_project", "no_target", "copy_chosen", "pending_project"):
            v.pop(k, None)
        with self.lock:
            self.vols[v["mount"]] = v
        audit.log("copy_refused_already_copied", name=v.get("name"), uuid=v.get("volume_uuid"), mount=v.get("mount"), of_job=g["job_id"], roll=g.get("roll"), path=how,
                  note="already copied and verified: nothing copied (Copy again needs a typed reason)")
        if first:
            notify.alert("already_copied", g["text"], card_key=v.get("name"), level="warn", dedupe="alreadycopied:%s:%s" % (v.get("volume_uuid") or v.get("name"), g["job_id"]), telegram=False)

    def copy_again(self, key, mount=None, reason=""):
        """The deliberate second step from the already-copied warning: copies the card AGAIN into the same project, as a new roll, only with a typed reason (kept on the job and in the audit log)."""
        reason = " ".join(str(reason or "").split())
        if len(reason) < 3:
            raise ValueError("Type a few words on why this card is copied again. Nothing was copied.")
        if not rolemod.may_offload():
            raise ValueError("This Mac is not the primary (role: %s), so it cannot start a copy. Plug the card into the primary Mac." % rolemod.role())
        proj = self.active_project()
        if not proj:
            raise ValueError("No project is set. Nothing was copied.")
        with self.lock:
            vs = [v for v in self.vols.values() if (v.get("drive_key") or choice.make_key(v)) == key and v.get("kind") == "card"]
            if mount:
                vs = [v for v in vs if v.get("mount") == mount]
            if not vs:
                raise KeyError("no remembered card with key %s is plugged in" % key)
            v = vs[0]
            g = v.get("already_copied") or dupcard.check(proj["id"], v)
            if not g or g.get("kind") != "already":
                raise ValueError("This card is not marked as already copied: press Start offload instead.")
            if self.find_job_for(v):
                raise ValueError("This card is being copied already. Nothing was started.")
            ready, _n = self.backup_ready(proj["id"])
            if not ready:
                raise ValueError(self.NO_DRIVE_MSG)
            v["copy_again_ok"], v["copy_again_reason"] = True, reason[:200]
            v.pop("already_copied", None)
        audit.log("copy_again", name=v.get("name"), key=key, of_job=g["job_id"], reason=reason[:200])
        notify.resolve("alreadycopied:%s:%s" % (v.get("volume_uuid") or v.get("name"), g["job_id"]))
        threading.Thread(target=self._safe, args=(self._run_start, v), daemon=True).start()
        return {"ok": True}

    def discard_duplicate(self, job_id, who="user"):
        """'Remove this unfinished duplicate' (his click only). Refused unless the job is a duplicate of an earlier verified job AND that original holds every file
        byte-identical by checksum on both copy drives (dupcard.audit). Removes the duplicate's folder on each drive (dupremove), keeps the job as canceled with the reason,
        and writes an audit line before and after. Nothing else is touched; the original is never part of what is removed."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if not job:
            raise KeyError("no job %s" % job_id)
        info = dupcard.duplicate_info(job)
        if not info:
            raise ValueError("This copy is not a duplicate of an earlier verified copy. Nothing was removed.")
        if not info["can_discard"] or job["state"] in ("running", "queued"):
            raise ValueError("This duplicate is still copying. Wait for it to stop, then remove it. Nothing was removed.")
        for _ in range(60):                                   # a finished job may still be writing its thumbnails and reports to the drives (post phase): wait for that, never delete under it
            if job_id not in self.running:
                break
            time.sleep(0.5)
        else:
            raise ValueError("This duplicate is still finishing its reports. Try again in a minute. Nothing was removed.")
        orig = db.one("SELECT * FROM job WHERE id=?", (info["of_job"],))
        ok, probs = dupcard.audit(self, job, orig)
        if not ok:
            audit.log("duplicate_discard_refused", job=job_id, of_job=orig["id"], who=who, problems=probs[:10])
            raise ValueError("Not removed: the original (%s) does not hold every file byte-identical on both drives. %s%s" % (orig.get("roll") or "job %s" % orig["id"], " ".join(probs[:3]), " ..." if len(probs) > 3 else ""))
        keep, targets = [], []
        for role in ("A", "B"):
            f, _n, _r = dupcard.dest_dir(self, orig["id"], role)
            if f:
                keep.append(f)
        for role in ("A", "B"):
            d = db.one("SELECT * FROM job_dest WHERE job_id=? AND role=?", (job_id, role))
            if not d or not d.get("rel_dir") or not d.get("drive_id"):
                continue                                      # this copy never got a folder: nothing to remove there
            f, nm, root = dupcard.dest_dir(self, job_id, role)
            if not f:
                raise ValueError("Copy %s drive (%s) of the duplicate is not connected: connect it so the duplicate is removed from both drives. Nothing was removed." % (role, nm or role))
            targets.append((role, f, root))
        audit.log("duplicate_discard_started", job=job_id, of_job=orig["id"], who=who, roll=job.get("roll"), folders=[t[1] for t in targets])
        out = {}
        for role, f, root in targets:
            try:
                out[role] = dupremove.discard_folder(f, root, keep)
            except dupremove.Refused as e:
                audit.log("duplicate_discard_stopped", job=job_id, role=role, why=str(e), done=out)
                raise ValueError("Stopped on Copy %s: %s. %s" % (role, e, "Copy " + ", ".join(out) + " was already removed." if out else "Nothing was removed."))
        why = "Removed duplicate of %s (job %s) by %s on %s" % (orig.get("roll") or "an earlier roll", orig["id"], who, db.now())
        db.run("UPDATE job SET state='cancelled', reason=? WHERE id=?", (why, job_id))
        audit.log("duplicate_discarded", job=job_id, of_job=orig["id"], who=who, removed=out)
        return {"ok": True, "removed": out, "of_job": orig["id"]}

    def next_roll(self, project_id, camera_id, letter, card):
        """The next reel name for a CAMERA, shared by every card of that camera in the project (A007, A008 ... never A007 twice, so post never gets two reels with one name).
        The counter is the highest number any of this camera's jobs already carries, plus one."""
        prefix = letter or "R"
        top = 0
        # The counter is per PROJECT and prefix, never per camera: two cameras whose labels give the same letter (or none: FX6 and C70 both 'R') must not both
        # start at 001, because the reel is the Tape name in the ALE and post would get two different cards with one name.
        for r in db.q("SELECT roll FROM job WHERE project_id=? AND roll IS NOT NULL", (project_id,)):
            m = re.match(r"^%s(\d+)$" % re.escape(prefix), r["roll"] or "")
            if m:
                top = max(top, int(m.group(1)))
        if not camera_id:
            top = max(top, int((card or {}).get("next_roll") or 1) - 1)
        n = top + 1
        if card:
            db.run("UPDATE card SET next_roll=? WHERE id=?", (n + 1, card["id"]))
        return "%s%03d" % (prefix, n)

    def create_job(self, proj, day, v, card, cam, ev, dec, how, resolved):
        stamp = time.strftime("%Y%m%d-%H%M%S")
        cardid = slug(v["name"]) + (("-" + v["volume_uuid"][-4:]) if v.get("volume_uuid") else "")
        roll = None
        if resolved and card:
            letter = ident.letter_of(cam["label"]) if cam else None
            roll = self.next_roll(proj["id"], cam["id"] if cam else card.get("camera_id"), letter, card)
        operator = (card or {}).get("operator") or (cam or {}).get("operator") if resolved else None
        jid = db.run("INSERT INTO job(project_id,day_id,card_id,state,source_path,source_uuid,source_name,source_serial,roll,algo,created,guess_json,camera_id,operator,card_label,identity,identity_reason) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (proj["id"], day["id"], card["id"] if card and resolved else None, "queued", v["mount"], v.get("volume_uuid"), v["name"], v.get("hw_serial"), roll,
                      db.get_setting("algo", "xxh64"), db.now(), json.dumps({"evidence": ev, "decision": {k: dec[k] for k in ("action", "level", "reason")}, "how": how, "unresolved_stamp": "%s-%s" % (stamp, cardid),
                                                                              **({dupcard.GUESS_AGAIN: v["copy_again_reason"]} if v.get("copy_again_reason") else {}),
                                                                              **({"partial_of": v["_partial_of"]["job_id"], "partial_new": v["_partial_of"]["new"]} if v.get("_partial_of") else {})}),
                      cam["id"] if cam and resolved else None, operator, card["card_label"] if card and resolved else None,
                      "resolved" if resolved else "unresolved", dec["reason"] if not resolved else (how or dec["reason"])))
        try:
            snap = cardinfo.snapshot(v, card)
            kind, clip_type = foldertree.kind_of_source(v["mount"])      # RV / RA / RP from the card's own FILES, read now while it is mounted (a card filed later may be gone)
            snap["clip_type"] = clip_type
            db.run("UPDATE job SET card_json=?, kind=? WHERE id=?", (json.dumps(snap), kind, jid))      # which card this came from, frozen now (no SMART, ever)
        except Exception:
            log.exception("card record")
        audit.log("job_created", job=jid, project=proj["name"], identity="resolved" if resolved else "unresolved", reason=dec["reason"])
        return jid

    @staticmethod
    def _role_choice(job):
        try:
            return json.loads(job.get("role_choice") or "{}")
        except ValueError:
            return {}

    def _prepare_roles(self, job, roles, existing):
        """Tree mode, for the copies about to be written: is the root an allowed place, are the structure's fixed folders there (created empty, idempotent, links refused), and is the card's
        own roll folder claimed (an existing folder of that name is never adopted). -> (fails {role: text}, claimed {role: rel_dir with prefix}). One copy failing never touches another."""
        fails, claimed = {}, {}
        lay = json.loads(job["layout_json"]) if job.get("layout_json") else None
        proj = db.one("SELECT name FROM project WHERE id=?", (job["project_id"],))
        if lay:
            tree = foldertree.tree_at_rev(job["project_id"], lay["rev"])
        else:                                                      # an unresolved card: the structure in force builds its fixed folders now; the card is filed when its camera is known
            dn = (db.one("SELECT n FROM shoot_day WHERE id=?", (job["day_id"],)) or {}).get("n")
            cur = foldertree.tree_for_day(job["project_id"], dn)
            tree = cur["tree"] if cur else None
        for role, (row, v) in roles.items():
            try:
                why = foldertree.destination_refusal(v["mount"], role, job.get("source_path"))
                if why:
                    raise foldertree.TreeError(why)
                if tree is None:
                    raise foldertree.TreeError("the folder structure of this job is missing")
                prefix = self.dest_prefix(v).strip("/")
                created, total = foldertree.ensure_tree(v["mount"], prefix, tree, proj["name"])
                if created:
                    db.event("tree_created", "Created %d folders on %s" % (len(created), row["name"]), job["id"])
            except foldertree.TreeError as e:
                fails[role] = str(e)
        return fails, claimed

    def _claim_roles(self, job, roles, existing):
        """After the answer to "which copies go ahead" is settled: make each card's own roll folder (claimed with mkdir; an existing one is never adopted, -2 / -3 is taken).
        A copy that already has its folder (resume, retry) keeps it. -> (claimed {role: rel_dir with prefix}, fails {role: text})."""
        lay = json.loads(job["layout_json"])
        claimed, fails = {}, {}
        for role, (row, v) in roles.items():
            if existing.get(role, {}).get("rel_dir"):
                continue
            try:
                claimed[role], n = foldertree.claim_landing(v["mount"], self.dest_prefix(v).strip("/"), lay["rel"])
                if n > 1:
                    notify.alert("folder_suffix", "A folder named %s already existed on %s, so this card went into %s." % (os.path.basename(lay["rel"]), row["name"], os.path.basename(claimed[role])),
                                 card_key=self.job_view_key(job["id"]), level="warn", dedupe="suffix:%s:%s" % (job["id"], role), job_id=job["id"])
            except foldertree.TreeError as e:
                fails[role] = str(e)
        return claimed, fails

    def _ask_role_choice(self, job_id, bad, ok_roles, notes):
        """One copy cannot get its folders and nothing is copied yet: the job waits and the page asks "Copy to A now" / "Wait for B". The card stays not safe to format until BOTH copies verify."""
        bad_txt = "; ".join("Backup %s could not create its folders: %s" % (r, w) for r, w in bad.items())
        msg = "%s. You can choose to copy to %s now and finish %s when it is fixed." % (bad_txt, " and ".join(ok_roles), " and ".join(bad))
        st = {"state": "ask", "failed": bad, "ok": list(ok_roles), "at": db.now()}
        db.run("UPDATE job SET state='waiting', reason=?, role_choice=? WHERE id=?", (msg[:300], json.dumps(st), job_id))
        for r in bad:
            db.run("INSERT INTO job_dest(job_id,role,state,reason) VALUES(?,?,?,?) ON CONFLICT(job_id,role) DO UPDATE SET state='failed', reason=excluded.reason", (job_id, r, "failed", bad[r]))
        notify.alert("role_choice", msg[:300] + " The card is not safe to format until both copies are verified.", card_key=self.job_view_key(job_id), level="bad",
                     dedupe="rolechoice:%s" % job_id, job_id=job_id)
        audit.log("role_choice_asked", job=job_id, failed=list(bad), ok=list(ok_roles))

    def choose_role(self, job_id, action):
        """The answer to the question above. 'copy_now': copy to the working drive(s); the failed copy stays open (Retry finishes it). 'wait': nothing starts; Retry asks again."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if not job:
            raise KeyError("no such job")
        st = self._role_choice(job)
        if st.get("state") != "ask":
            raise ValueError("job %s is not waiting for that answer" % job_id)
        if action == "wait":
            st["waiting"] = True
            db.run("UPDATE job SET role_choice=? WHERE id=?", (json.dumps(st), job_id))
            audit.log("role_choice", job=job_id, answer="wait")
            return {"ok": True, "action": "wait"}
        if action != "copy_now":
            raise ValueError("action is copy_now or wait")
        db.run("UPDATE job SET role_choice=?, state='queued', reason=NULL WHERE id=?", (json.dumps({"state": "go", "skip": list(st.get("failed") or {}), "at": db.now()}), job_id))
        notify.resolve("rolechoice:%s" % job_id)
        audit.log("role_choice", job=job_id, answer="copy_now", ok=st.get("ok"))
        self.schedule(job_id)
        return {"ok": True, "action": "copy_now"}

    def pin_layout(self, job_id):
        """Folder structure builder: the first time a RESOLVED job is scheduled in tree mode, its layout (path without drive prefix, shoot day, roll number, kind, tree revision) is written
        to the job and never recomputed: resume, retry, a late Copy B or the Drive copy, and a tree edited in between all reuse it. -> the fresh job row. Legacy projects: unchanged."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if job.get("layout_json") or job["identity"] != "resolved" or not job.get("camera_id"):
            return job
        proj = db.one("SELECT * FROM project WHERE id=?", (job["project_id"],))
        day = db.one("SELECT * FROM shoot_day WHERE id=?", (job["day_id"],))
        cam = db.one("SELECT * FROM camera WHERE id=?", (job["camera_id"],))
        card = db.one("SELECT * FROM card WHERE id=?", (job["card_id"],)) if job.get("card_id") else None
        lay = foldertree.pin(job, proj, day, cam, card, job.get("source_name"))
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if lay and lay.get("missing"):
            db.event("template_missing", "folder structure: " + "; ".join(lay["missing"]), job_id)
        return job

    def layout(self, job):
        if job.get("layout_json"):
            try:
                return json.loads(job["layout_json"])["rel"]
            except (ValueError, KeyError):
                pass
        proj = db.one("SELECT name FROM project WHERE id=?", (job["project_id"],))
        day = db.one("SELECT * FROM shoot_day WHERE id=?", (job["day_id"],))
        if job["identity"] == "resolved" and job.get("camera_id"):
            cam = db.one("SELECT label FROM camera WHERE id=?", (job["camera_id"],))
            base = "%s/D%02d_%s/%s_%s" % (proj["name"], day["n"], day["date"], slug(cam["label"]), slug(job.get("operator") or "NoOperator"))
            roll = job["roll"] or "ROLL"
            tpl = foldertree.legacy_tpl(job["project_id"])          # the layout this project started with (snapshot per Mac); destination path wildcards (dit/wildcards.py); empty = the layout above
            if tpl and not wildcards.validate(tpl):
                path, missing = wildcards.resolve(tpl, {"project": proj["name"], "day": day["n"], "date": day["date"], "camera": slug(cam["label"]), "operator": slug(job.get("operator") or "NoOperator"),
                                                        "roll": roll, "card": job.get("card_label"), "volume": job.get("source_name"), "source_folder": job.get("source_name")}, self._prescan_metas(job, tpl))
                if missing:
                    db.event("template_missing", "destination template: " + "; ".join(missing), job["id"])
                if path:
                    return path
        else:
            g = json.loads(job["guess_json"] or "{}")
            base = "%s/_UNRESOLVED/%s" % (proj["name"], g.get("unresolved_stamp") or "card")
            roll = "CARD"
        return base + "/" + roll

    def _prescan_metas(self, job, tpl):
        """Clip metadata for clip-level tokens, read from the card BEFORE the copy only when the template uses such a token (a few file headers, never the whole card)."""
        if not any(t in wildcards.CLIP_TOKENS for t in wildcards.TOKEN.findall(tpl)) or not job.get("source_path") or not os.path.isdir(job["source_path"]):
            return []
        out = []
        try:
            for rel, _size, _mt in engine.list_source(job["source_path"], [])[:12]:
                if meta.is_media(rel):
                    out.append({"technical": meta.probe(os.path.join(job["source_path"], rel))})
        except Exception:
            log.exception("prescan")
        return out

    def dest_prefix(self, v):
        """The project folder sits at the volume root on every backup drive (no _DIT-OFFLOADS wrapper). The mount guard still runs before every write."""
        return projroot.prefix(v.get("name"))

    def unique_rel_dir(self, job, root, want, own_rel):
        """A name clash never replaces anything: if <root>/<want> exists and is not this job's own, use -2, -3 ..."""
        cand, k = want, 1
        while os.path.exists(os.path.join(root, cand)) and cand != own_rel:
            k += 1; cand = "%s-%d" % (want, k)
        return cand

    # ---- scheduling ------------------------------------------------------
    def schedule(self, job_id):
        if not rolemod.may_offload():
            return                                  # a fenced machine lets a running copy finish but starts no new one
        with self.lock:
            if job_id in self.running:
                return
            job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
            if not job or (job["state"] == "done" and not self._d_wanted(job)):
                return
            proj = db.one("SELECT * FROM project WHERE id=?", (job["project_id"],))
            key = self.job_view_key(job_id)
            if proj["status"] != "open" or (self.active_project() and self.active_project()["id"] != proj["id"] and job["state"] == "queued"):
                db.run("UPDATE job SET state='blocked', reason='the project is not active' WHERE id=?", (job_id,))
                return
            import shutil
            if shutil.disk_usage(os.path.dirname(db._path) or config.DATA).free / 1e9 < float(db.get_setting("min_free_block_gb", 5)):
                db.run("UPDATE job SET state='blocked', reason='the internal disk is nearly full (job journal needs room)' WHERE id=?", (job_id,))
                notify.alert("internal_full", "Not starting: the internal disk has under 5 GB free.", card_key=key, level="bad", dedupe="intfull:%s" % job_id, job_id=job_id)
                return
            ch0 = self._role_choice(job)
            if ch0.get("state") == "ask":
                return                                  # waiting for the answer to "Copy to A now / Wait for B": nothing starts, reconcile leaves it alone
            try:
                job = self.pin_layout(job_id)           # folder structure builder: layout, shoot day and roll number are pinned once per job
            except foldertree.TreeError as e:
                db.run("UPDATE job SET state='blocked', reason=? WHERE id=?", ("Not started. The folder structure has a problem: %s" % e, job_id))
                notify.alert("tree_invalid", "Not started. The folder structure has a problem: %s" % e, card_key=key, level="bad", dedupe="treeinv:%s" % job_id, job_id=job_id)
                return
            assign = self.assignments(job["project_id"])
            conn, notes = {}, {}
            for role in ("A", "B"):
                row = assign[role]
                if not row:
                    notes[role] = "Copy %s is not assigned to this project" % role
                    continue
                v = self.vol_of_drive(row)
                if not v:
                    notes[role] = "Copy %s drive (%s) is not connected" % (role, row["name"])
                    continue
                if self.format_held(v["mount"], v):                  # a drive under Format (reviewed, probed or erasing) never receives a copy
                    notes[role] = "Copy %s drive %s is being formatted" % (role, row["name"])
                    continue
                why = guard.prove(v["mount"])
                if why:
                    notes[role] = "Copy %s drive %s: %s" % (role, row["name"], why)
                    continue
                conn[role] = (row, v)
            if len(conn) == 2 and volumes.physical_disk(conn["A"][1]["mount"]) == volumes.physical_disk(conn["B"][1]["mount"]) and volumes.physical_disk(conn["A"][1]["mount"]):
                notes["B"] = "Copy B is on the same physical disk as Copy A; it was refused (two copies must be on two disks)"
                del conn["B"]
            existing = {d["role"]: d for d in db.q("SELECT * FROM job_dest WHERE job_id=?", (job_id,))}
            card_new = any(existing.get(r, {}).get("state") == "complete" for r in ("A", "B")) and bool(self.card_unseen(job))
            for role in ("A", "B"):
                if existing.get(role, {}).get("state") == "complete":
                    if card_new and role in conn:          # the card came back with more on it (any job state, mhl_error and attention included): this copy is reopened for the new files (audit N1)
                        db.run("UPDATE job_dest SET state='pending', reason=NULL WHERE job_id=? AND role=?", (job_id, role))
                        existing[role] = {**existing[role], "state": "pending"}
                    else:
                        conn.pop(role, None)
            dconn = None                       # the Drive copy (role D): opt-in, locked by default, cascaded from a verified copy, never counted as copy A or B
            if db.get_setting("drive_copy_enabled", False) and assign.get("D"):
                drow = assign["D"]; dv = self.vol_of_drive(drow)
                if dv and guard.is_drive_copy(dv.get("name")) and not self.format_held(dv["mount"], dv) and not guard.prove(dv["mount"]):
                    dconn = (drow, dv)
            d_need = bool(dconn) and existing.get("D", {}).get("state") != "complete"
            need_roles = [r for r in ("A", "B") if existing.get(r, {}).get("state") != "complete" and r in conn]
            claimed = {}
            tree_on = bool(job.get("layout_json")) or (job["identity"] != "resolved" and foldertree.tree_for_day(job["project_id"], (db.one("SELECT n FROM shoot_day WHERE id=?", (job["day_id"],)) or {}).get("n")) is not None)
            if tree_on:                                 # tree mode: fixed folders on every copy that will be written, the card's own roll folder claimed, per-role failure
                fails, claimed = self._prepare_roles(job, {r: conn[r] for r in need_roles}, existing)
                if dconn and d_need:
                    why = foldertree.destination_refusal(dconn[1]["mount"], "D", job.get("source_path"))
                    if why:
                        fails["D"] = why
                        dconn, d_need = None, False
                for r, why in fails.items():
                    if r in ("A", "B"):
                        conn.pop(r, None)
                        notes[r] = "Copy %s drive %s could not create its folders: %s" % (r, assign[r]["name"] if assign.get(r) else r, why)
                need_roles = [r for r in need_roles if r not in fails]
                done_any = any(existing.get(r, {}).get("state") == "complete" for r in ("A", "B"))
                ch1 = self._role_choice(job)
                bad_ab = {r: w for r, w in fails.items() if r in ("A", "B")}
                if bad_ab and need_roles and not done_any and ch1.get("state") != "go":
                    self._ask_role_choice(job_id, bad_ab, need_roles, notes)           # Copy to A now / Wait for B: nothing is copied until the user answers
                    return
                if bad_ab and not need_roles and not done_any and not d_need:
                    msg = "Not started. No backup drive could create its folders. Nothing was copied. " + "; ".join(notes[r] for r in bad_ab)
                    db.run("UPDATE job SET state='blocked', reason=? WHERE id=?", (msg[:300], job_id))
                    for r in bad_ab:
                        db.run("INSERT INTO job_dest(job_id,role,state,reason) VALUES(?,?,?,?) ON CONFLICT(job_id,role) DO UPDATE SET state='failed', reason=excluded.reason", (job_id, r, "failed", bad_ab[r]))
                    notify.alert("tree_failed", msg[:300], card_key=key, level="bad", dedupe="treefail:%s" % job_id, job_id=job_id)
                    return
                for r in bad_ab:
                    notify.alert("tree_role_failed", "Backup %s could not create its folders: %s" % (r, bad_ab[r]), card_key=key, level="warn", dedupe="treefail:%s:%s" % (job_id, r), job_id=job_id)
            if job.get("layout_json") and need_roles:
                claimed, cfails = self._claim_roles(job, {r: conn[r] for r in need_roles}, existing)
                for r, why in cfails.items():
                    conn.pop(r, None)
                    notes[r] = "Copy %s drive %s could not create its folders: %s" % (r, assign[r]["name"] if assign.get(r) else r, why)
                    notify.alert("tree_role_failed", "Backup %s could not create its folders: %s" % (r, why), card_key=key, level="warn", dedupe="treefail:%s:%s" % (job_id, r), job_id=job_id)
                need_roles = [r for r in need_roles if r not in cfails]
                if cfails and not need_roles and not d_need and not any(existing.get(r, {}).get("state") == "complete" for r in ("A", "B")):
                    msg = "Not started. No backup drive could create its folders. Nothing was copied. " + "; ".join(notes[r] for r in cfails)
                    db.run("UPDATE job SET state='blocked', reason=? WHERE id=?", (msg[:300], job_id))
                    return
            incomplete_missing = [r for r in ("A", "B") if existing.get(r, {}).get("state") != "complete" and r not in conn]
            for role in ("A", "B"):
                if role in conn:
                    continue
                if existing.get(role, {}).get("state") != "complete":
                    db.run("INSERT INTO job_dest(job_id,role,state,reason) VALUES(?,?,?,?) ON CONFLICT(job_id,role) DO UPDATE SET state='missing', reason=excluded.reason",
                           (job_id, role, "missing", notes.get(role, "not connected")))
            if not need_roles and not d_need:
                done_roles = [r for r in ("A", "B") if existing.get(r, {}).get("state") == "complete"]
                if done_roles:
                    self._settle(job_id, db.one("SELECT * FROM job WHERE id=?", (job_id,)), None, notes)
                else:
                    reason = "no backup drive connected: " + "; ".join(notes.values())
                    db.run("UPDATE job SET state='waiting', reason=? WHERE id=?", (reason, job_id))
                    notify.alert("no_drive", "Waiting for a backup drive. " + "; ".join(notes.values()) + ". It starts by itself when one is connected.",
                                 card_key=key, level="warn", dedupe="nodrive:%s" % job_id, job_id=job_id)
                return
            # card needed?
            pending = db.one("SELECT COUNT(*) n FROM job_file_dest WHERE job_id=? AND state NOT IN ('verified') AND role IN (%s)" % ",".join("?" * len(need_roles)), [job_id] + need_roles)["n"]
            have_files = db.one("SELECT COUNT(*) n FROM job_file WHERE job_id=?", (job_id,))["n"]
            src_ok = self.source_is_job_card(job)
            if have_files == 0 and not src_ok and need_roles:
                db.run("UPDATE job SET state='paused', reason='the card is not connected' WHERE id=?", (job_id,))
                return
            dests = {}
            rel_first = self.layout(job)
            for role in ("A", "B"):
                done = existing.get(role, {}).get("state") == "complete"
                if role in need_roles or done:
                    row, v = (conn[role] if role in conn else (None, None))
                    if done and role not in conn:
                        drow = assign[role]; v = self.vol_of_drive(drow) if drow else None
                        if not v:
                            continue
                        row = drow
                    cur = existing.get(role, {}).get("rel_dir")
                    rel = cur or claimed.get(role) or self.unique_rel_dir(job, v["mount"], self.dest_prefix(v) + rel_first, None)
                    dests[role] = {"root": v["mount"], "rel_dir": rel, "drive_id": row["id"], "skip": done}
                    db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,rel_dir) VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,role) DO UPDATE SET "
                           "drive_id=excluded.drive_id, root=excluded.root, rel_dir=excluded.rel_dir, state=CASE WHEN job_dest.state='complete' THEN 'complete' ELSE 'pending' END, reason=NULL",
                           (job_id, role, row["id"], v["mount"], "pending", rel))
                    if not done:
                        db.run("UPDATE job_file_dest SET state='pending', error=NULL WHERE job_id=? AND role=? AND state IN ('failed','copying','mismatch')", (job_id, role))
            if d_need:
                drow, dv = dconn
                rel = existing.get("D", {}).get("rel_dir") or self.unique_rel_dir(job, dv["mount"], self.dest_prefix(dv) + rel_first, None)
                dests["D"] = {"root": dv["mount"], "rel_dir": rel, "drive_id": drow["id"], "skip": False, "cascade": True}
                db.run("INSERT INTO job_dest(job_id,role,drive_id,root,state,rel_dir) VALUES(?,?,?,?,?,?) ON CONFLICT(job_id,role) DO UPDATE SET "
                       "drive_id=excluded.drive_id, root=excluded.root, rel_dir=excluded.rel_dir, state='pending', reason=NULL", (job_id, "D", drow["id"], dv["mount"], "pending", rel))
                db.run("UPDATE job_file_dest SET state='pending', error=NULL WHERE job_id=? AND role='D' AND state IN ('failed','copying','mismatch')", (job_id,))
            if not dests:
                return
            d_only = not need_roles
            if not d_only:
                db.run("UPDATE job SET rel_dest=?, state='running', reason=NULL, started=COALESCE(started,?) WHERE id=?",
                       (next((dests[r]["rel_dir"] for r in ("A", "B") if r in dests), job["rel_dest"]), db.now(), job_id))
            prog = engine.Progress()
            prog.tele.job_id = job_id
            self._describe(prog, job, dests)
            stop = threading.Event()
            self.running[job_id] = {"progress": prog, "stop": stop, "roles": [r for r in dests if not dests[r].get("skip")]}
            t = threading.Thread(target=self._safe, args=(self._run_job, job_id, dests, notes, prog, stop, d_only), daemon=True, name="job-%d" % job_id)
            self.running[job_id]["thread"] = t
            t.start()

    def _d_wanted(self, job):
        """A finished job still owes the Drive copy when it is switched on, assigned to the project, connected and proven, and not yet complete."""
        if not db.get_setting("drive_copy_enabled", False):
            return False
        row = self.assignments(job["project_id"]).get("D")
        if not row or db.one("SELECT 1 FROM job_dest WHERE job_id=? AND role='D' AND state='complete'", (job["id"],)):
            return False
        v = self.vol_of_drive(row)
        return bool(v and guard.is_drive_copy(v.get("name")) and not guard.prove(v["mount"]))

    def _finalize_d(self, job_id, eng, dests):
        """A Drive-copy-only run on a job that was already settled: seal the MHL, mark the destination, write the job report once. The job's own
        state, alerts and reports are not touched."""
        d = dests.get("D")
        if not d or d.get("skip"):
            return
        s = eng.dest_summary("D")
        if s["complete"]:
            self._seal(job_id, "D", d, eng)
            db.run("UPDATE job_dest SET state='complete', reason=NULL, verified_files=?, finished=? WHERE job_id=? AND role='D'", (s["verified"], db.now(), job_id))
            audit.log("drive_copy_complete", job=job_id)
        else:
            why = eng.dead.get("D") or "incomplete"
            db.run("UPDATE job_dest SET state='failed', reason=? WHERE job_id=? AND role='D'", (why, job_id))
            audit.log("drive_copy_failed", job=job_id, why=why)
        self._d_report_once(job_id, dests)

    def _d_report_once(self, job_id, dests):
        try:                                   # best effort like the other reports: a failing report copy never changes the state of a finished job (audit M1)
            self._d_report_once_inner(job_id, dests)
        except Exception:
            log.exception("drive copy report (job %s)", job_id)

    def _d_report_once_inner(self, job_id, dests):
        """The Drive copy gets the card report (HTML + PDF) ONCE per job, beside the media. Never re-issued: the Drive is a live upload channel."""
        d = dests.get("D")
        if not d or d.get("skip"):
            return
        row = db.one("SELECT state FROM job_dest WHERE job_id=? AND role='D'", (job_id,))
        if not row or row["state"] != "complete" or os.path.isdir(os.path.join(d["root"], d["rel_dir"], "_REPORT")):
            return
        import shutil
        for fmt in ("html", "pdf"):
            r = db.one("SELECT path FROM report WHERE level='card' AND ref=? AND fmt=? ORDER BY rev DESC, id DESC LIMIT 1", ("job%d" % job_id, fmt))
            if r and r["path"] and os.path.isfile(r["path"]):
                out = guard.safe_mkdirs(d["root"], d["rel_dir"] + "/_REPORT")
                shutil.copyfile(r["path"], os.path.join(out, "card-report." + fmt))

    def _describe(self, prog, job, dests):
        """Disk facts for the live page (from the volume records the watcher already holds) and per-volume limits."""
        t = prog.tele
        t.card = job.get("card_label") or job.get("source_name")
        t.disks["src"] = live.disk_meta(self.vols.get(job["source_path"])) if job.get("source_path") else {"name": job.get("source_name")}
        limits = db.get_setting("write_limits", {}) or {}
        rlimits = db.get_setting("read_limits", {}) or {}
        for role, d in dests.items():
            if d.get("skip"):
                continue
            m = live.disk_meta(self.vols.get(d["root"]))
            t.disks[role] = m or {"name": d["root"]}
            lim = limits.get(m.get("name")) or limits.get(role)
            if lim:
                d["limit_mbs"] = float(lim)
            rlim = rlimits.get(m.get("name")) or rlimits.get(role)
            if rlim:
                d["read_limit_mbs"] = float(rlim)
        keys = []
        for role, m in t.disks.items():
            k = m.get("key") or m.get("name")
            keys += ["%s|read" % k] if role == "src" else ["%s|write" % k, "%s|read" % k]
        try:
            t.hist = live.history_for(keys)
        except Exception:
            t.hist = {}

    def _run_job(self, job_id, dests, notes, prog, stop, d_only=False):
        self.keep.acquire()
        try:
            job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
            key = self.job_view_key(job_id)
            miss = [r for r in ("A", "B") if r not in dests] if not d_only else []
            if miss:
                notify.alert("one_copy", "ONE COPY ONLY - %s. Not safe to eject or format yet. It completes by itself when the missing drive is plugged in." %
                             "; ".join(notes.get(r, "Copy %s not connected" % r) for r in miss), card_key=key, level="bad", dedupe="onecopy:%s" % job_id, job_id=job_id)
                for r in miss:
                    pj = self.assignments(job["project_id"]).get(r)
                    if pj:
                        notify.alert("drive_missing", "Copy %s drive %s is not connected." % (r, pj["name"]), card_key=pj["name"], level="warn", dedupe="drivemissing:%s:%s" % (job["project_id"], r))
            if not d_only:
                notify.resolve("nodrive:%s" % job_id)
            src = job["source_path"] if self.source_is_job_card(job, need_known=False) and not d_only else None       # a Drive-copy-only run never reads the card; a DIFFERENT card on the same mount path is never read as this job's (audit H4)
            settings = {k: db.get_setting(k) for k in ("source_verify", "free_margin", "stall_secs", "settle_secs", "reserve_gb", "reserve_gb_by_role", "allow_partial", "allow_duplicates")}
            try:
                gj = json.loads(job.get("guess_json") or "{}")
            except Exception:
                gj = {}
            if gj.get("partial_of"):                  # a card with new files beyond an earlier offload copies ONLY the new ones (engine.plan drops what the earlier verified job holds)
                settings["allow_duplicates"], settings["allow_partial"], settings["partial_job"] = False, True, True
            elif gj.get(dupcard.GUESS_AGAIN):         # "Copy again" with his typed reason: everything, whatever the duplicate switches say
                settings["allow_duplicates"], settings["allow_partial"] = True, True
            rl = db.get_setting("read_limits", {}) or {}
            settings["src_read_limit"] = float(rl.get((prog.tele.disks.get("src") or {}).get("name")) or rl.get("src") or 0) or None
            eng = engine.Offload(job_id, src, dests, job["algo"], prog, stop, self.hooks, settings)
            try:
                src_ok = eng.run()
            except engine.SourceLost as e:
                db.run("UPDATE job SET state='paused', reason=? WHERE id=?", ("%s%s" % (WAIT_CARD, e), job_id))      # reconcile_jobs leaves it alone: only the card coming back (or Retry) wakes it, so a pulled card costs no CPU
                notify.alert("card_removed", "Copy paused: the card was removed or stopped reading (%s). Plug it back; it resumes and only unfinished files are redone." % e,
                             card_key=key, level="warn", dedupe="cardgone:%s" % job_id, job_id=job_id)
                return
            except engine.Halted as e:
                db.run("UPDATE job SET state='paused', reason=? WHERE id=?", (str(e), job_id))
                notify.alert("card_halted", "Copy halted: %s" % e, card_key=key, level="bad", dedupe="halted:%s" % job_id, job_id=job_id)
                return
            except engine.Stopped:
                db.run("UPDATE job SET state='paused', reason='paused by you' WHERE id=?", (job_id,))
                return
            except engine.Blocked as e:
                db.run("UPDATE job SET state='blocked', reason=? WHERE id=?", (str(e), job_id))
                notify.alert("blocked", "Copy stopped: %s" % e, card_key=key, level="bad", dedupe="blocked:%s:%s" % (job_id, str(e)[:30]), job_id=job_id)
                return
            if d_only:
                self._finalize_d(job_id, eng, dests)
            else:
                self._finalize(job_id, eng, src_ok, dests, notes)
                self._d_report_once(job_id, dests)
        except Exception as e:
            log.exception("job %s", job_id)
            db.run("UPDATE job SET state='failed', reason=? WHERE id=?", ("internal error: %s" % e, job_id))
            notify.alert("copy_error", "Copy error: %s" % e, card_key=self.job_view_key(job_id), level="bad", dedupe="err:%s" % job_id, job_id=job_id)
        finally:
            try:
                prog.tele.final = True
                live.keep_final(self, job_id, prog)
                live.record_speeds(job_id, prog)
            except Exception:
                log.exception("live final")
            with self.lock:
                self.running.pop(job_id, None)
                again = job_id in self.card_back_while_running
                self.card_back_while_running.discard(job_id)
            self.post_phase.discard(job_id)
            self.keep.release()
            if again:                                  # the card came back with more on it while this run was ending: schedule() reopens the copies for the new files (audit N1)
                threading.Thread(target=self._safe, args=(self.schedule, job_id), daemon=True).start()
            if getattr(self, "dailies", None):
                self.dailies.wake()                    # the proxy / dailies queue resumes after an offload (it never runs while a card copies)
            try:
                if db.one("SELECT 1 FROM job WHERE id=? AND state IN ('done','one_copy')", (job_id,)):
                    from . import locate as _locate
                    _locate.on_job_complete(job_id)    # the finished copy's clips enter the object finder's queue, newest first (it runs after the proxies and never while a card copies)
            except Exception:
                log.exception("locate on_job_complete")
            threading.Thread(target=self._safe, args=(self.reconcile_jobs,), daemon=True).start()

    # ---- finishing -------------------------------------------------------
    def _finalize(self, job_id, eng, src_ok, dests, notes):
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        key = self.job_view_key(job_id)
        eng.progress.phase = "finalizing"
        tele = eng.progress.tele
        tele.phase("mhl", of=sum(1 for d in dests.values() if not d.get("skip")))
        if src_ok is not None:              # a run without the card says nothing: it never erases an earlier "the card read back differently" (0). Only a real re-read of the card changes it.
            db.run("UPDATE job SET source_verified=? WHERE id=?", (int(src_ok), job_id))
        for role, d in dests.items():
            if d.get("skip"):
                continue
            s = eng.dest_summary(role)
            if s["complete"]:
                self._seal(job_id, role, d, eng)
                tele.item("mhl")
                db.run("UPDATE job_dest SET state='complete', reason=NULL, verified_files=?, finished=? WHERE job_id=? AND role=?", (s["verified"], db.now(), job_id, role))
            else:
                bad = db.q("SELECT rel,error FROM job_file_dest WHERE job_id=? AND role=? AND state!='verified' LIMIT 3", (job_id, role))
                why = eng.dead.get(role) or "; ".join("%s: %s" % (b["rel"], b["error"] or "not verified") for b in bad) or "incomplete"
                db.run("UPDATE job_dest SET state='failed', reason=? WHERE job_id=? AND role=?", (why, job_id, role))
                notify.alert("verification_failed" if any("hash" in (b["error"] or "") for b in bad) else "copy_error",
                             "Copy %s did not verify: %s" % (role, why), card_key=key, level=("warn" if role == "D" else "bad"), dedupe="destfail:%s:%s" % (job_id, role), job_id=job_id)
        self._settle(job_id, db.one("SELECT * FROM job WHERE id=?", (job_id,)), eng, notes, src_ok)

    def _seal(self, job_id, role, d, eng):
        """MHL + official completeness check for one finished destination. The MHL must LIST what we verified: an empty hash list (or a generation that
        misses verified files) is an error, never a quietly empty MHL (Silverstack wrote none when its stored destination matched a volume it had never hashed)."""
        root = os.path.join(d["root"], d["rel_dir"])
        known = {os.path.join(root, r["rel"]): r["hash"] for r in db.q("SELECT rel,hash FROM job_file_dest WHERE job_id=? AND role=? AND state='verified'", (job_id, role))}
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        mhl_path, ok, note = None, None, None
        try:
            if not known:
                raise RuntimeError("the hash list for this copy is empty: no verified file to put in an MHL")
            if job.get("layout_json") and role in ("A", "B"):         # the card record of this roll, written on the backup drive only and BEFORE the MHL is sealed, so the MHL lists it
                try:
                    ci = cardinfo.write_file(d["root"], d["rel_dir"], job, role)
                    known[ci] = engine.hash_file(ci, job["algo"])
                except Exception:
                    log.exception("card info file")
            try:
                from . import projects as _pj
                _pd = _pj.details(job["project_id"])
            except Exception:
                _pd = {}
            mhl_path = mhl.write_generation(root, known, job["algo"], comment=cardinfo.mhl_comment(job, cardinfo.for_job(job)), location=(_pd.get("location") or None), author=_pd.get("dit"))      # the project's DIT name and location go into the MHL creator info
            listed = mhl.entries(mhl_path) if mhl_path else set()
            lost = sorted(os.path.relpath(p, root) for p in known if os.path.relpath(p, root) not in listed)
            if not listed or lost:
                raise RuntimeError("the MHL lists %d file(s) but %d verified file(s) are missing from it (%s)" % (len(listed), len(lost), ", ".join(lost[:3]) or "empty"))
            total_gb = job["total_bytes"] / 1e9
            if db.get_setting("mhl_official_check", True) and total_gb <= float(db.get_setting("mhl_check_max_gb", 20)):
                ok, note = mhl.official_check(root)
            audit.log("mhl_written", job=job_id, role=role, path=mhl_path, official_check=ok, listed=len(listed))
        except BaseException as e:
            note = "MHL failed: %s" % e
            ok = False
            db.event("mhl_error", "Copy %s: %s" % (role, note), job_id)
            notify.alert("mhl_failed", "ASC MHL could not be written for Copy %s: %s" % (role, e), card_key=self.job_view_key(job_id), level="bad", dedupe="mhl:%s:%s" % (job_id, role), job_id=job_id)
        db.run("UPDATE job_dest SET mhl_ok=?, mhl_path=?, reason=? WHERE job_id=? AND role=?", (None if ok is None else int(ok), mhl_path, None if ok is not False else note, job_id, role))

    def retry_mhl(self, job_id):
        """Retry only the ASC MHL of a job in the 'mhl_error' state: the copies are already verified, nothing is copied or read again except for the MHL itself."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if not job or job["state"] != "mhl_error":
            raise ValueError("job %s has no MHL error to retry" % job_id)
        for d in db.q("SELECT * FROM job_dest WHERE job_id=? AND state='complete' AND role!='D'", (job_id,)):
            if not d.get("mhl_path") or d.get("mhl_ok") != 1:
                self._seal(job_id, d["role"], d, None)
        audit.log("retry_mhl", job=job_id)
        self._settle(job_id, db.one("SELECT * FROM job WHERE id=?", (job_id,)), None, {}, job["source_verified"])

    def _settle(self, job_id, job, eng, notes, src_ok="unset"):
        key = self.job_view_key(job_id)
        comp = [d for d in db.q("SELECT * FROM job_dest WHERE job_id=?", (job_id,)) if d["state"] == "complete" and d["role"] != "D"]    # the Drive copy is never copy A or B
        for d in list(comp):                   # a stored complete flag is not trusted: recount against the files the job knows (audit C1)
            if (d.get("reason") or "").startswith(REVERIFY_BAD):      # a later re-read found this copy damaged or missing a file: it does not count until a clean full re-verify (data-safety-08)
                comp.remove(d)
                continue
            miss = engine.missing_files(job_id, d["role"])
            if miss:
                comp.remove(d)
                db.run("UPDATE job_dest SET state='missing', reason=? WHERE job_id=? AND role=?", ("%d file(s) of this card are not on copy %s yet (e.g. %s)" % (len(miss), d["role"], miss[0].split("/")[-1]), job_id, d["role"]))
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        try:                                   # alert if the verification method ever changes (a real ShotPut upgrade silently went size-only for two weeks)
            meth = "%s+readback+%s" % (job["algo"], "source" if db.get_setting("source_verify", True) else "nosource")
            prev = db.get_setting("last_verify_method", None)
            if prev and prev != meth:
                notify.alert("verify_method_changed", "The verification method changed from %s to %s. Check the settings before trusting new offloads." % (prev, meth), level="warn", dedupe="vm:%s:%s" % (prev, meth))
            db.set_setting("last_verify_method", meth)
        except Exception:
            log.exception("verify method")
        sv = job["source_verified"]
        no_mhl = [d["role"] for d in comp if not d.get("mhl_path") or d.get("mhl_ok") == 0]
        if len(comp) >= 2 and sv is None and getattr(eng, "source_unreadable", False):
            state, unsafe, reason = "attention", 1, "both copies are verified, but re-reading the card at the end failed (the card or reader errored). Keep the card: do NOT format it until it has been checked."
        elif len(comp) >= 2 and sv != 0 and not no_mhl:
            state, unsafe, reason = "done", 0, None
        elif len(comp) >= 2 and sv != 0:
            why = "; ".join((db.one("SELECT reason FROM job_dest WHERE job_id=? AND role=?", (job_id, r_)) or {}).get("reason") or "" for r_ in no_mhl).strip("; ")
            state, unsafe, reason = "mhl_error", 1, "MHL error: both copies are verified byte for byte, but the ASC MHL for copy %s is missing or failed its check%s. Not marked safe. Retry the MHL." % (",".join(no_mhl), (" (" + why + ")") if why else "")
        elif len(comp) >= 2:
            state, unsafe, reason = "attention", 1, job_id and "two copies verified, but re-reading the card gave different bytes (flaky card or reader). Do NOT format the card."
        elif len(comp) == 1:
            miss = [r for r in ("A", "B") if r not in [d["role"] for d in comp]]
            state, unsafe = "one_copy", 1
            reason = "ONE COPY ONLY - " + "; ".join(db.one("SELECT COALESCE(reason,'missing') r FROM job_dest WHERE job_id=? AND role=?", (job_id, m))["r"] if db.one("SELECT 1 FROM job_dest WHERE job_id=? AND role=?", (job_id, m)) else "Copy %s not connected" % m for m in miss)
        else:
            state, unsafe, reason = "failed", 1, "no copy verified"
        unseen = self.card_unseen(db.one("SELECT * FROM job WHERE id=?", (job_id,))) if comp else []
        if unseen:                           # the card is mounted and holds files this job never copied: never "done" / "safe" (audit N1)
            state, unsafe = "attention", 1
            reason = ("the card holds %d file(s) this job has not copied yet (e.g. %s). Plug in the backup drives so they are copied; do NOT format the card." % (len(unseen), unseen[0].split("/")[-1]))
        unread = db.q("SELECT rel, MAX(error) why FROM job_file_dest WHERE job_id=? AND state='skipped' GROUP BY rel ORDER BY rel", (job_id,))
        if unread:                           # careful mode: files the card could not give. Everything else is verified; the card is NOT cleared.
            state, unsafe = "attention", 1
            reason = ("%d file(s) on the card could not be read and were skipped once (not retried, to spare the card): %s. Everything else is copied and verified. "
                      "Do NOT format the card. Retry only after the card or reader has been checked." % (len(unread), "; ".join("%s (%s)" % (u["rel"].split("/")[-1], u["why"]) for u in unread[:6])))
        if state in ("done", "one_copy", "mhl_error") and not comp:          # a job with no verified copy is never done, safe or copied, whatever the code above decided (fix/no-target-no-copied)
            state, unsafe, reason = "failed", 1, "no copy verified"

        def commit_state():
            db.run("UPDATE job SET state=?, unsafe=?, reason=?, finished=? WHERE id=?", (state, unsafe, reason, db.now() if state == "done" else None, job_id))
            audit.log("job_" + state, job=job_id, copies=len(comp))
            try:
                from . import gaps, clearance
                gaps.bump()                                    # a job reached a final state: the gap report changes
                clearance.after_settle(job_id)                 # a signed job that stopped being valid raises its alert once
            except Exception:
                log.exception("card safety after settle")

        def announce():
            notify.resolve("onecopy:%s" % job_id) if state == "done" else None
            notify.resolve("nodrive:%s" % job_id)
            if state == "done":
                # a completion is only a completion: an unresolved identity has its own bell alert ('unresolved_identity'), never a note on this one (Telegram tiers, 2026-11-11)
                notify.alert("safe", "Safe to eject: 2 verified copies, %d files, %.1f GB." % (job["total_files"], job["total_bytes"] / 1e9), card_key=key,
                             level="ok", dedupe="safe:%s:%d" % (job_id, len(comp)), job_id=job_id, project_id=job["project_id"])
                notify.resolve_job(job_id, ("one_copy", "no_drive", "blocked", "card_removed", "copy_error"))
            elif state == "one_copy":
                notify.alert("one_copy", reason + ". Not safe to eject or format yet.", card_key=key, level="bad", dedupe="onecopy:%s" % job_id, job_id=job_id)
            elif state == "attention":
                notify.alert("source_mismatch", reason, card_key=key, level="bad", dedupe="srcmm:%s" % job_id, job_id=job_id)
            elif state == "failed":
                notify.alert("copy_error", "No copy verified. Do not format the card.", card_key=key, level="bad", dedupe="failed:%s" % job_id, job_id=job_id)

        def build_meta():
            # metadata and thumbnails: AFTER the state and the 'safe' alert are written (speed-4). Best effort: they never change the copy's status.
            try:
                if comp and (not job.get("meta_done") or {d["role"] for d in comp} != set(json.loads(job.get("mhl_json") or "[]"))):
                    first = comp[0]
                    tele = getattr(getattr(eng, "progress", None), "tele", None)
                    recs = clipmeta.build(job_id, os.path.join(first["root"], first["rel_dir"]), tele)
                    try:
                        from . import expect
                        flags = expect.annotate(job_id, recs)             # information only: never changes the copy's status
                        for r_ in recs:
                            clipmeta.refresh_record(job_id, r_["file"], r_)
                        if flags:
                            notify.alert("settings_check", "Settings check (info only): %d difference(s). %s" % (len(flags), "; ".join(flags[:4])), card_key=key, level="info",
                                         dedupe="settings:%s" % job_id, telegram=False, job_id=job_id)
                    except Exception:
                        log.exception("settings check")
                    try:                                               # decode check results: alerts for confirmed failures, pending clips to the idle worker
                        clipmeta.store_counts(job_id)
                        clipmeta.decode_alerts(job_id)
                        clipmeta.kick_pending(job_id)
                    except Exception:
                        log.exception("decode check")
                    for d in comp:
                        clipmeta.write_to_drive(job_id, d["role"], recs)
                    self._camera_agreement(job_id, recs)
                    db.run("UPDATE job SET meta_done=1, mhl_json=? WHERE id=?", (json.dumps([d["role"] for d in comp]), job_id))
                    _gap_bump()                    # the clip dates the gap order reads are in now
                    try:                           # look for a clapperboard in the verified copy, in the background (own low-priority thread; waits while a copy runs)
                        slatereader.schedule(job_id, os.path.join(first["root"], first["rel_dir"]))
                    except Exception:
                        log.exception("slate reader")
            except Exception as e:
                log.exception("metadata")
                notify.alert("meta_failed", "Metadata could not be written: %s" % e, card_key=key, level="info", dedupe="meta:%s" % job_id, telegram=False)
        def build_reports():
            try:
                from . import reports
                tele = getattr(getattr(eng, "progress", None), "tele", None)
                if tele:
                    tele.phase("reports", of=2)
                reports.build_job_reports(job_id)
                try:
                    from . import reports2                       # thumbnail / clip / volume reports of the project's (or Mac's) preset (best effort, like the card report)
                    reports2.build_for_job(job_id, reports2.preset_for_project(job["project_id"]))
                except Exception:
                    log.exception("preset reports")
                if tele: tele.item("reports")
                reports.build_day_reports(job["day_id"])
                if tele:
                    tele.item("reports")
                    tele.finish_phase("reports")
            except Exception as e:
                log.exception("reports")
                notify.alert("report_failed", "Report could not be built: %s" % e, card_key=key, level="warn", dedupe="rep:%s" % job_id, telegram=False)

        if db.get_setting("done_before_metadata", True):    # speed-4: the job is 'Verified: safe to eject' as soon as both copies and the card check pass; thumbnails, metadata and reports follow
            commit_state(); announce()
            if state == "done":
                self.post_phase.add(job_id)                  # the card is no longer read and no copy is running: eject, take-over and forget do not count this job as a copy any more
            build_meta(); build_reports()
        else:                                                # the older order (the test suite switches to it): metadata first, the state after it
            build_meta(); commit_state(); build_reports(); announce()
        self.sync_layout(job_id)

    @staticmethod
    def model_agrees(cam, models):
        """True when the camera model the clips name fits the camera: a model that contains the other, an ffmpeg 'lavf' tag, or a GoPro's encoder name ("GoPro AVC encoder" is the ENCODER, it names no model) on a GoPro."""
        import re
        gp = "gopro" in ident.norm((cam.get("brand") or "") + (cam.get("model") or "")) or ident.norm(cam.get("model") or "").startswith(("hero", "max"))
        ms = [m for m in (models or ()) if not (gp and re.match(r"(?i)^gopro (avc|hevc) encoder", str(m)))]
        if not ms:
            return True
        return any(ident.norm(cam["model"]) in ident.norm(m) or ident.norm(m) in ident.norm(cam["model"]) or str(m).lower().startswith("lav") for m in ms)

    def _camera_agreement(self, job_id, recs):
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        cam = db.one("SELECT * FROM camera WHERE id=?", (job["camera_id"],)) if job.get("camera_id") else None
        if not cam:
            return
        serials = {r["technical"].get("body_serial") for r in recs if r["technical"].get("body_serial")}
        models = {r["technical"].get("camera") for r in recs if r["technical"].get("camera")}
        if not cam.get("body_serial") and len(serials) == 1 and job.get("identity") == "resolved":      # serial is optional: learn it from the clips
            learnt = next(iter(serials))
            db.run("UPDATE camera SET body_serial=? WHERE id=? AND body_serial IS NULL", (learnt, cam["id"]))
            audit.log("camera_serial_from_clips", camera=cam["label"], serial=learnt, job=job_id)
            cam = dict(cam, body_serial=learnt)
        bad = []
        if cam.get("body_serial") and serials and any(ident.norm(s) != ident.norm(cam["body_serial"]) for s in serials):
            bad.append("clips carry serial %s but %s is %s" % (", ".join(sorted(serials)), cam["label"], cam["body_serial"]))
        bodies = {(" ".join(x for x in (r["technical"].get("body_make"), r["technical"].get("body_model")) if x)) for r in recs if r["technical"].get("body_model")}
        if bodies:
            models = bodies               # the body the header names is the camera; the `camera` string can be the ENCODER ("AVC Coding") or only the maker, so it is not compared when a body model is there
        if cam.get("model") and not self.model_agrees(cam, models):
            bad.append("clips say %s but %s is %s" % (", ".join(sorted(models)), cam["label"], cam["model"]))
        if bad:
            notify.alert("camera_mismatch", "The clips on this card seem to come from a different camera than assigned: " + "; ".join(bad), card_key=self.job_view_key(job_id),
                         level="warn", dedupe="cammm:%s" % job_id, job_id=job_id)

    # ---- resolving -------------------------------------------------------
    def resolve_identity(self, job_id, camera_id, card_label=None, operator=None, write_id_file=False):
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if not job or job["identity"] != "unresolved":
            raise ValueError("this job is not waiting for an identity")
        cam = db.one("SELECT * FROM camera WHERE id=? AND project_id=?", (camera_id, job["project_id"]))
        if not cam:
            raise ValueError("pick one of this project's cameras")
        operator = operator or cam.get("operator")
        label = card_label or (job["source_name"] or "x")          # 2026-11-11: the card's own name, no prefix
        card = db.one("SELECT * FROM card WHERE project_id=? AND card_label=?", (job["project_id"], label))
        if not card:
            tok = None
            if write_id_file:
                src = job["source_path"]
                if src and os.path.isdir(src):
                    try: tok = volumes.write_card_id(src, "2T5-%s-%d" % (label, int(time.time())))
                    except OSError as e: raise ValueError("could not write the id file: %s" % e)
            cid = db.run("INSERT INTO card(project_id,camera_id,operator,card_label,serial,volume_uuid,volume_name,id_token,created) VALUES(?,?,?,?,?,?,?,?,?)",
                         (job["project_id"], cam["id"], operator, label, job["source_serial"], job["source_uuid"], job["source_name"], tok, db.now()))
            card = db.one("SELECT * FROM card WHERE id=?", (cid,))
        roll = self.next_roll(job["project_id"], cam["id"], ident.letter_of(cam["label"]), card)
        db.run("UPDATE job SET camera_id=?, operator=?, card_id=?, card_label=?, identity='resolved', identity_reason=?, roll=?, meta_done=0 WHERE id=?",
               (cam["id"], operator, card["id"], label, "resolved by you: %s" % cam["label"], roll, job_id))
        audit.log("resolve", job=job_id, camera=cam["label"], operator=operator, card=label)
        _gap_bump()                                        # the card now belongs to a camera: the gap report groups by camera
        notify.resolve("unres:%s" % job_id)
        db.run("UPDATE alert SET level='ok', text=substr(text,1,instr(text,' Identity needs you')-1) WHERE job_id=? AND kind='safe' AND active=1 AND instr(text,' Identity needs you')>0", (job_id,))    # the banner no longer says the identity is open (review ux-shoot-day-07)
        self.sync_layout(job_id)
        j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if j["state"] in ("done", "one_copy", "attention", "mhl_error"):
            self._settle(job_id, j, None, {})
        return db.one("SELECT * FROM job WHERE id=?", (job_id,))

    # ---- the camera the card's own files name, added and filed by itself ----------------------------------------------------------------------------
    @staticmethod
    def same_model_cameras(cameras, det):
        mm = ident.norm((det or {}).get("model") or "")
        lab = ident.norm((det or {}).get("label") or "")
        return [c for c in cameras if ident.norm(c.get("model") or "") and mm and (ident.norm(c["model"]) in lab or mm in ident.norm(c["model"]))]

    def auto_camera_ok(self, cameras, det):
        """True only for a CONFIDENT detection (sidecar model plus clip metadata or naming) in a project with NO camera of that model. Two cameras of one model, a weak or conflicting detection: ask as before."""
        return bool(det and det.get("confident") and db.get_setting("auto_camera_add", True) and not self.same_model_cameras(cameras, det))

    def add_detected_camera(self, project_id, det):
        from . import projects
        cid = projects.add_camera(project_id, projects.next_camera_label(project_id), det.get("maker") or "", det.get("model") or det["label"])
        return db.one("SELECT * FROM camera WHERE id=?", (cid,))

    def note_auto_camera(self, job_id, auto, card=None):
        """Remember (in the job's own record, so the Undo and the report can say it) which camera was added or picked by itself, and audit-log it."""
        job = db.one("SELECT guess_json, card_id FROM job WHERE id=?", (job_id,))
        g = json.loads(job["guess_json"] or "{}")
        g["auto_camera"] = {**auto, "card_id": (card or {}).get("id") or job.get("card_id"), "at": db.now()}
        db.run("UPDATE job SET guess_json=? WHERE id=?", (json.dumps(g), job_id))
        audit.log("auto_camera", job=job_id, camera=auto["camera"], detected=auto["label"], how=auto["how"])

    def auto_identity(self, job_id):
        """The same rule for a card that already sits in _UNRESOLVED (existing cards, run once after the deploy): the project's one camera of that model, or a new camera from the detection; the card is then
        FILED by the normal re-file path (resolve_identity > sync_layout: a same-volume rename on every connected copy, checksums and MHL untouched, nothing re-copied). Ambiguous or weak: refused."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if not job or job["identity"] != "unresolved":
            raise ValueError("this job is not waiting for an identity")
        g = json.loads(job.get("guess_json") or "{}")
        det = ident.detect(((g.get("evidence") or {}).get("items")) or [])
        if not det or not det.get("confident"):
            raise ValueError("the card's files do not name the camera with enough confidence: choose the camera yourself")
        cams = db.q("SELECT * FROM camera WHERE project_id=?", (job["project_id"],))
        same = self.same_model_cameras(cams, det)
        if len(same) > 1:
            raise ValueError("this project has %d cameras of that model: choose the camera yourself" % len(same))
        if same:
            cam, how = same[0], "existing"
        else:
            if not db.get_setting("auto_camera_add", True):
                raise ValueError("adding a camera by itself is switched off")
            cam, how = self.add_detected_camera(job["project_id"], det), "added"
        auto = {"camera_id": cam["id"], "camera": cam["label"], "label": det["label"], "how": how, "basis": det["basis"][:2]}
        j = self.resolve_identity(job_id, cam["id"])
        self.note_auto_camera(job_id, auto, db.one("SELECT * FROM card WHERE id=?", (j["card_id"],)) if j.get("card_id") else None)
        return db.one("SELECT * FROM job WHERE id=?", (job_id,))

    def move_to_layout(self, job_id):
        """Move a job's folders on every connected copy to where self.layout(job) says (a same-volume rename; clip metadata folder with it; DB paths, MHL path and audit updated). Used by Undo."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        want = self.layout(job)
        for d in db.q("SELECT * FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL AND role!='D'", (job_id,)):
            pre = self.dest_prefix({"name": os.path.basename(d["root"].rstrip("/"))})
            want_d = pre + want
            if d["rel_dir"] == want_d or guard.prove(d["root"]):
                continue
            tgt = self.unique_rel_dir(job, d["root"], want_d, None)
            guard.safe_mkdirs(d["root"], os.path.dirname(tgt))
            os.rename(os.path.join(d["root"], d["rel_dir"]), os.path.join(d["root"], tgt))
            old_meta, new_meta = clipmeta.meta_rel(d["rel_dir"]), clipmeta.meta_rel(tgt)
            if os.path.isdir(os.path.join(d["root"], old_meta)):
                guard.safe_mkdirs(d["root"], os.path.dirname(new_meta))
                os.rename(os.path.join(d["root"], old_meta), os.path.join(d["root"], new_meta))
            mp = d.get("mhl_path")
            old_abs = os.path.join(d["root"], d["rel_dir"])
            db.run("UPDATE job_dest SET rel_dir=?, mhl_path=? WHERE job_id=? AND role=?", (tgt, (os.path.join(d["root"], tgt) + mp[len(old_abs):]) if mp and mp.startswith(old_abs) else mp, job_id, d["role"]))
            db.run("UPDATE job SET rel_dest=? WHERE id=?", (tgt, job_id))
            audit.log("move", job=job_id, role=d["role"], src=d["rel_dir"], dst=tgt, rechecked_checksums=False)
            self.tidy_unresolved(d["root"], d["rel_dir"])

    def tidy_unresolved(self, root, old_rel):
        """_UNRESOLVED exists only while a card waits in it: when a card leaves, the folders it leaves behind are removed if they are EMPTY (never a file; scratch.drop_empty_dirs)."""
        parts = (old_rel or "").split("/")
        if "_UNRESOLVED" not in parts:
            return
        top = os.path.join(root, *parts[:parts.index("_UNRESOLVED") + 1])
        try:
            for g in scratch.drop_empty_dirs(top):
                audit.log("unresolved_tidy", removed=os.path.relpath(g, root))
        except (OSError, ValueError):
            log.exception("tidy _UNRESOLVED")

    def undo_auto_camera(self, job_id):
        """Undo what the app did by itself: the card goes back to _UNRESOLVED (same-volume rename, nothing deleted, nothing re-copied); a camera the app added is removed again when nothing else uses it."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        g = json.loads((job or {}).get("guess_json") or "{}")
        auto = g.get("auto_camera")
        if not job or not auto or auto.get("undone") or job_id in self.running:
            raise ValueError("nothing to undo for this card")
        if job["camera_id"] != auto["camera_id"]:
            raise ValueError("this card has been changed since: undo is no longer possible")
        db.run("UPDATE job SET identity='unresolved', identity_reason=?, camera_id=NULL, card_id=NULL, card_label=NULL, roll=NULL, operator=NULL, layout_json=NULL, meta_done=0 WHERE id=?",
               ((g.get("decision") or {}).get("reason") or "undone: the camera was added by itself and is no longer assigned", job_id))
        self.move_to_layout(job_id)
        if auto.get("card_id") and not db.one("SELECT 1 x FROM job WHERE card_id=? LIMIT 1", (auto["card_id"],)):
            db.run("DELETE FROM card WHERE id=?", (auto["card_id"],))
        if auto["how"] == "added" and not db.one("SELECT 1 x FROM job WHERE camera_id=? LIMIT 1", (auto["camera_id"],)) and not db.one("SELECT 1 x FROM card WHERE camera_id=? LIMIT 1", (auto["camera_id"],)):
            db.run("DELETE FROM camera_lens WHERE camera_id=?", (auto["camera_id"],))
            db.run("DELETE FROM camera WHERE id=?", (auto["camera_id"],))
        auto["undone"] = True
        g["auto_camera"] = auto
        db.run("UPDATE job SET guess_json=? WHERE id=?", (json.dumps(g), job_id))
        audit.log("auto_camera_undo", job=job_id, camera=auto["camera"])
        _gap_bump()
        notify.alert("unresolved_identity", "Undone: %s is no longer assigned to this card. It is filed under _UNRESOLVED again." % auto["camera"], card_key=self.job_view_key(job_id), level="warn", dedupe="unres:%s" % job_id, job_id=job_id)
        return db.one("SELECT * FROM job WHERE id=?", (job_id,))

    def detected_offer(self, job):
        """For a card whose own files name the camera but whose project has none for it: {label, camera_label, maker, model} (the ONE prefilled step), else None."""
        if not job or job["identity"] != "unresolved":
            return None
        try:
            g = json.loads(job.get("guess_json") or "{}")
        except ValueError:
            return None
        det = ident.detect(((g.get("evidence") or {}).get("items")) or [])
        if not det:
            return None
        from . import projects
        return {"label": det["label"], "camera_label": projects.next_camera_label(job["project_id"]), "maker": det.get("maker") or "", "model": det.get("model") or det["label"]}

    def resolve_detected(self, job_id):
        """One click: add the camera the card's files name to the project (name, brand and model prefilled from the detection) and file this card under it (resolve_identity)."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        offer = self.detected_offer(job)
        if not offer:
            raise ValueError("this card has no detected camera to add")
        from . import projects
        cid = projects.add_camera(job["project_id"], offer["camera_label"], offer["maker"], offer["model"])
        return self.resolve_identity(job_id, cid)

    def sync_layout(self, job_id):
        """Move a resolved job's folders from _UNRESOLVED into place on every connected drive. A rename on the same drive:
        checksums unchanged, nothing re-copied, a taken name gets a new folder (-2)."""
        job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
        if job["identity"] != "resolved" or job_id in self.running:
            return
        if not db.one("SELECT 1 FROM job_dest WHERE job_id=? AND rel_dir LIKE '%/_UNRESOLVED/%' LIMIT 1", (job_id,)):
            return                                          # nothing of this job sits in _UNRESOLVED: nothing to file (and no layout to pin late)
        try:
            job = self.pin_layout(job_id)                   # tree mode: the layout is pinned now, at the moment the camera becomes known
        except foldertree.TreeError as e:
            notify.alert("tree_invalid", "Could not file the card: the folder structure has a problem: %s" % e, card_key=self.job_view_key(job_id), level="warn", dedupe="treeinv2:%s" % job_id, job_id=job_id)
            return
        tree_mode = bool(job.get("layout_json"))
        want = self.layout(job)
        for d in db.q("SELECT * FROM job_dest WHERE job_id=? AND state='complete' AND root IS NOT NULL AND role!='D'", (job_id,)):
            pre = self.dest_prefix({"name": os.path.basename(d["root"].rstrip("/"))})         # a system volume is written only under its dedicated folder (_DIT-OFFLOADS), also when the card is filed later
            want_d = pre + want
            if d["rel_dir"] == want_d or "/_UNRESOLVED/" not in "/" + (d["rel_dir"] or ""):
                continue
            if guard.prove(d["root"]):
                continue
            tgt = self.unique_rel_dir(job, d["root"], want_d, None)
            try:
                if tree_mode:
                    lay = json.loads(job["layout_json"])
                    pj = db.one("SELECT name FROM project WHERE id=?", (job["project_id"],))
                    foldertree.ensure_tree(d["root"], pre.strip("/"), foldertree.tree_at_rev(job["project_id"], lay["rev"]), pj["name"])
                    guard.safe_mkdirs(d["root"], os.path.dirname(tgt), strict=True)
                else:
                    guard.safe_mkdirs(d["root"], os.path.dirname(tgt))
                os.rename(os.path.join(d["root"], d["rel_dir"]), os.path.join(d["root"], tgt))
                old_meta, new_meta = clipmeta.meta_rel(d["rel_dir"]), clipmeta.meta_rel(tgt)
                if os.path.isdir(os.path.join(d["root"], old_meta)):
                    guard.safe_mkdirs(d["root"], os.path.dirname(new_meta))
                    os.rename(os.path.join(d["root"], old_meta), os.path.join(d["root"], new_meta))
                mp, old_abs = d.get("mhl_path"), os.path.join(d["root"], d["rel_dir"])
                db.run("UPDATE job_dest SET rel_dir=?, mhl_path=? WHERE job_id=? AND role=?", (tgt, (os.path.join(d["root"], tgt) + mp[len(old_abs):]) if mp and mp.startswith(old_abs) else mp, job_id, d["role"]))      # the MHL path moves with the folder
                db.run("UPDATE job SET rel_dest=? WHERE id=?", (tgt, job_id))
                audit.log("move", job=job_id, role=d["role"], src=d["rel_dir"], dst=tgt, rechecked_checksums=False)
                self.tidy_unresolved(d["root"], d["rel_dir"])
            except (OSError, foldertree.TreeError, guard.GuardError) as e:
                notify.alert("move_failed", "Could not file the card on %s: %s" % (d["role"], e), card_key=self.job_view_key(job_id), level="warn", dedupe="mv:%s:%s" % (job_id, d["role"]), job_id=job_id)
        if db.one("SELECT meta_done FROM job WHERE id=?", (job_id,))["meta_done"] == 0:
            j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
            comp = db.q("SELECT * FROM job_dest WHERE job_id=? AND state='complete' AND role!='D'", (job_id,))
            if comp:
                recs = clipmeta.build(job_id, os.path.join(comp[0]["root"], comp[0]["rel_dir"]))
                for c in comp:
                    clipmeta.write_to_drive(job_id, c["role"], recs)
                db.run("UPDATE job SET meta_done=1 WHERE id=?", (job_id,))
                _gap_bump()
                try:
                    slatereader.schedule(job_id, os.path.join(comp[0]["root"], comp[0]["rel_dir"]))
                except Exception:
                    log.exception("slate reader")
                try:
                    from . import reports
                    reports.build_job_reports(job_id); reports.build_day_reports(j["day_id"])
                except Exception:
                    log.exception("reports after resolve")

    # ---- reconcile / controls -------------------------------------------
    def reconcile_jobs(self):
        try:
            self.repair_phantom_jobs()
            self.resume_no_target()
            self.resume_waiting_cards()
            self.sweep_stale_alerts()
        except Exception:
            log.exception("no-target repair / resume")
        for j in db.q("SELECT id,state FROM job WHERE state IN ('waiting','paused','blocked','one_copy','attention','queued') ORDER BY id"):
            if j["id"] in self.running:
                continue
            if j["state"] == "paused" and ((db.one("SELECT reason FROM job WHERE id=?", (j["id"],)) or {}).get("reason") or "").startswith(("paused by you", "halted:", WAIT_CARD)):
                continue
            self.schedule(j["id"])
        for j in db.q("SELECT id FROM job WHERE identity='resolved' AND state IN ('done','one_copy')"):
            self.sync_layout(j["id"])
        for p in db.q("SELECT DISTINCT project_id FROM job WHERE roll_no IS NOT NULL"):          # two Macs gave one camera the same roll number: say so (the folders did not merge: the second got -2)
            for c in foldertree.roll_clashes(p["project_id"]):
                notify.alert("roll_clash", "Two cards of %s have the same roll number R%02d (jobs %s). Their folders are separate; check the roll names." % (c["cam_slug"], c["roll_no"], ", ".join(map(str, c["jobs"]))),
                             card_key=c["cam_slug"], level="warn", dedupe="rollclash:%s:%s:%s" % (p["project_id"], c["cam_slug"], c["roll_no"]), telegram=False)
        if db.get_setting("drive_copy_enabled", False):
            for j in db.q("SELECT * FROM job WHERE state='done' AND id NOT IN (SELECT job_id FROM job_dest WHERE role='D' AND state='complete') ORDER BY id"):
                if j["id"] not in self.running and self._d_wanted(j):
                    self.schedule(j["id"])

    def pause(self, job_id):
        r = self.running.get(job_id)
        if r:
            r["stop"].set()

    CANCELABLE = ("queued", "waiting", "blocked", "attention", "paused")

    def cancel_job(self, job_id, why="canceled by you"):
        """Cancel a job that has copied nothing (a wrongly detected card, a phantom). Only the job's own bookkeeping changes (state 'cancelled'); no file on any drive is touched,
        the source is not read or written, and a job with any copied or verified file is refused (it is a real offload: pause or resolve it instead)."""
        with self.lock:
            j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
            if not j:
                raise KeyError("no such job")
            if job_id in self.running or j["state"] not in self.CANCELABLE:
                raise ValueError("job %s is %s: only a job that has not started copying can be cancelled" % (job_id, "running" if job_id in self.running else j["state"]))
            if db.one("SELECT 1 FROM job_file_dest WHERE job_id=? AND state NOT IN ('pending','skipped') LIMIT 1", (job_id,)) or \
               db.one("SELECT 1 FROM job_dest WHERE job_id=? AND state='complete' LIMIT 1", (job_id,)):
                raise ValueError("job %s has copied files: it is a real offload and cannot be cancelled" % job_id)
            db.run("UPDATE job SET state='cancelled', reason=?, finished=? WHERE id=?", (why[:200], db.now(), job_id))
            db.run("UPDATE alert SET active=0 WHERE job_id=? AND active=1", (job_id,))
            audit.log("job_cancelled", job=job_id, source=j.get("source_path"), note=why[:200])
        return True

    def retry(self, job_id):
        j = db.one("SELECT state FROM job WHERE id=?", (job_id,))
        if not j:
            raise KeyError("no such job")
        if job_id in self.running:
            raise ValueError("job %s is running: a retry would reset files that are being copied" % job_id)      # nothing is reset under a running copy (F18)
        if j["state"] == "cancelled":
            raise ValueError("job %s was cancelled: it cannot be retried" % job_id)
        if j["state"] == "mhl_error":
            threading.Thread(target=self._safe, args=(self.retry_mhl, job_id), daemon=True).start()
            return
        db.run("UPDATE job_dest SET state='failed', reason='retry of skipped files' WHERE job_id=? AND state='complete' AND role!='D' AND EXISTS "
               "(SELECT 1 FROM job_file_dest x WHERE x.job_id=job_dest.job_id AND x.role=job_dest.role AND x.state='skipped')", (job_id,))
        db.run("UPDATE job_file_dest SET state='pending', error=NULL WHERE job_id=? AND state IN ('failed','mismatch','skipped')", (job_id,))
        db.run("UPDATE job SET role_choice=NULL WHERE id=?", (job_id,))             # Retry asks the folder question again (Copy B's folders may be fixed now)
        db.run("UPDATE job SET state='queued', reason=NULL WHERE id=? AND state NOT IN ('running','done')", (job_id,))
        audit.log("retry", job=job_id)
        self.schedule(job_id)

    # ---- re-verify / spot check -----------------------------------------
    def reverify(self, job_ids, full=True, sample=None, who="user"):
        """Re-read every verified file on every connected copy and compare with the recorded hash; plus the official MHL check."""
        out = {"checked": 0, "bad": [], "missing": [], "mhl": {}}
        import random
        for jid in job_ids:
            job = db.one("SELECT * FROM job WHERE id=?", (jid,))
            if not job:
                continue
            changed = False
            for d in db.q("SELECT * FROM job_dest WHERE job_id=? AND state='complete'", (jid,)):
                if not d["root"] or guard.prove(d["root"]) or not os.path.isdir(os.path.join(d["root"], d["rel_dir"])):
                    out["missing"].append("job %d copy %s not connected" % (jid, d["role"])); continue
                rows = db.q("SELECT rel,hash FROM job_file_dest WHERE job_id=? AND role=? AND state='verified'", (jid, d["role"]))
                if sample:
                    rows = random.sample(rows, min(sample, len(rows)))
                bad_here = []
                for r in rows:
                    p = os.path.join(d["root"], d["rel_dir"], r["rel"])
                    try:
                        h = engine.hash_file(p, job["algo"])
                    except OSError:
                        bad_here.append("%s (copy %s): missing or unreadable" % (r["rel"], d["role"])); continue
                    out["checked"] += 1
                    if h != r["hash"]:
                        bad_here.append("%s (copy %s): hash differs" % (r["rel"], d["role"]))
                if full and mhl.available():
                    ok, txt = mhl.official_check(os.path.join(d["root"], d["rel_dir"]))
                    out["mhl"]["%d%s" % (jid, d["role"])] = ok
                out["bad"] += bad_here
                if d["role"] == "D":
                    continue                                       # the Drive copy is never copy A or B: it cannot make a job unsafe
                if bad_here:                                       # the copy no longer counts as verified: the job leaves 'Safe to eject' until a clean full re-verify
                    db.run("UPDATE job_dest SET reason=? WHERE job_id=? AND role=?", ("%s: %s" % (REVERIFY_BAD, "; ".join(bad_here[:3])), jid, d["role"]))
                    changed = True
                elif not sample and (d.get("reason") or "").startswith(REVERIFY_BAD):
                    db.run("UPDATE job_dest SET reason=NULL WHERE job_id=? AND role=?", (jid, d["role"]))     # a full, clean re-read clears it
                    changed = True
            if changed and jid not in self.running:
                try:
                    self._settle(jid, db.one("SELECT * FROM job WHERE id=?", (jid,)), None, {}, "unset")
                except Exception:
                    log.exception("settle after re-verify (job %s)", jid)
        audit.log("reverify", who=who, jobs=job_ids, checked=out["checked"], bad=len(out["bad"]), sample=sample)
        if out["bad"]:
            notify.alert("verification_failed", "Re-verification found %d problem(s): %s" % (len(out["bad"]), "; ".join(out["bad"][:3])), card_key="re-verify", level="bad",
                         dedupe="reverify:%s" % ",".join(map(str, job_ids)))
        return out

    def spot_check(self, drive_row, v):
        if any(db.one("SELECT 1 FROM job_dest WHERE job_id=? AND drive_id=?", (jid, drive_row["id"])) for jid in self.running):
            return
        jobs = [r["job_id"] for r in db.q("SELECT job_id FROM job_dest WHERE drive_id=? AND state='complete' ORDER BY job_id DESC LIMIT 5", (drive_row["id"],))]
        if jobs:
            res = self.reverify(jobs, full=False, sample=6, who="spot-check on plug-in")
            self.tasks["spot:%d" % drive_row["id"]] = res
