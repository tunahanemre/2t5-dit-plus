"""The object finder's sync (spec 2.3, 2.4): small, additive, OUTSIDE dual's signature.  Each Mac AUTHORS the rows of what it analyzed; the other Mac pulls them.

Server side (`serve`): GET /api/locate/changes?after=<seq>&limit=400[&author=<slot>] on the signed node route.  Without `author`, or with this Mac's own slot, it serves the rows this Mac authored.
With `author` = the REQUESTER's own slot it serves the copy this Mac holds of the requester's rows (a wiped Mac getting its own work back).  Any other author is refused.  Read-only connection,
2 s busy timeout, two requests at a time.  One stream orders `locate_run` and `locate_frame` rows by `seq`.

Client side (`Puller`): one cursor per (peer, author) that also stores the peer's db_id (a changed lineage resets the cursor to 0), the cursor advances only after the apply transaction commits,
rows apply with INSERT OR IGNORE (never updates, never deletes), one transaction at most every 30 s and only when something changed.  A peer without the route answers 404: tried again every 10 minutes,
quietly.  Nothing here pauses anything else."""
from __future__ import annotations
import json
import logging
import threading
import time

from . import db, locate_store as S

log = logging.getLogger("dit.locate.sync")
PAGE = 400
EVERY_S = 30.0
NOROUTE_RETRY_S = 600.0
SEM = threading.BoundedSemaphore(2)
RUN_COLS = ("run_id", "job_id", "rel", "slot", "engine", "opts", "quick", "explicit", "frames_total", "dur_ms", "n_all", "ts", "seq")
FRAME_COLS = ("run_id", "t_ms", "grp", "job_id", "rel", "slot", "kind", "ref_ms", "boxes", "tries", "err", "seconds", "seq")


class Refused(Exception):
    pass


def my_db_id():
    try:
        from . import dual
        return dual.meta_get("db_id") or "none"
    except Exception:                                                       # noqa: BLE001  a database without the dual tables (a test, a single-machine install)
        return "none"


def _ro():
    from . import repl
    return repl._ro_conn(db._path)


def serve(after=0, limit=PAGE, author=None, requester_slot=None):
    """The rows this Mac holds for `author` (itself by default), after `after`, oldest first, at most `limit`."""
    mine = S.my_slot()
    if author is None or int(author) == mine:
        who = mine
    elif requester_slot is not None and int(author) == int(requester_slot):
        who = int(author)                                                    # the requester's own rows, held here
    else:
        raise Refused("this Mac serves its own rows, or the requester's own rows; no other author")
    limit = max(1, min(int(limit), PAGE))
    if not SEM.acquire(blocking=False):
        raise Refused("busy: try again in a moment")
    c = _ro()
    try:
        after = int(after or 0)
        runs = [("run", dict(r)) for r in c.execute("SELECT %s FROM locate_run WHERE slot=? AND seq>? ORDER BY seq LIMIT ?" % ",".join(RUN_COLS), (who, after, limit + 1))]
        frames = [("frame", dict(r)) for r in c.execute("SELECT %s FROM locate_frame WHERE slot=? AND seq>? ORDER BY seq LIMIT ?" % ",".join(FRAME_COLS), (who, after, limit + 1))]
    finally:
        c.close()
        SEM.release()
    allr = sorted(runs + frames, key=lambda x: (x[1]["seq"], 0 if x[0] == "run" else 1))
    more = len(allr) > limit
    allr = allr[:limit]
    return {"items": [{"t": t, "row": r} for t, r in allr], "next": allr[-1][1]["seq"] if allr else after, "more": more, "db_id": my_db_id(), "slot": mine}


def apply_items(items, expect_slot):
    """INSERT OR IGNORE the rows in ONE transaction.  A row whose slot is not `expect_slot` or fails validation is refused and counted.  -> (applied, refused, touched clips)."""
    from . import locate_vocab as V
    ap, bad, touched = [0], [0], set()
    spec = db.get_setting("purge_spec", None) or {}
    purged_jobs = {int(k) for k in (spec.get("jobs") or {}) if str(k).isdigit()}

    def go(c):
        for it in items:
            row, t = dict((it or {}).get("row") or {}), (it or {}).get("t")
            try:
                slot_ok = int(row.get("slot", -1)) == int(expect_slot)
            except (TypeError, ValueError):
                slot_ok = False
            if not slot_ok or t not in ("run", "frame"):
                bad[0] += 1
                continue
            try:
                jid = int(row.get("job_id"))
            except (TypeError, ValueError):
                bad[0] += 1
                continue
            if jid in purged_jobs:
                bad[0] += 1
                continue
            rel = row.get("rel")
            if not isinstance(rel, str) or not (1 <= len(rel) <= 512) or "\0" in rel or ".." in rel.replace("\\", "/").split("/"):
                bad[0] += 1
                continue
            rid = row.get("run_id")
            if not isinstance(rid, str) or not (1 <= len(rid) <= 64):
                bad[0] += 1
                continue
            if t == "run":
                opts_raw = row.get("opts")
                if not isinstance(opts_raw, str) or len(opts_raw) > 8192:
                    bad[0] += 1
                    continue
                try:
                    row["opts"] = json.dumps(V.normalize(json.loads(opts_raw)), sort_keys=True)
                except (ValueError, TypeError):
                    bad[0] += 1
                    continue
            else:
                if row.get("kind") not in S.KINDS or not isinstance(row.get("grp"), str) or not (1 <= len(row["grp"]) <= 16):
                    bad[0] += 1
                    continue
                if row.get("boxes") is not None:
                    try:
                        row["boxes"] = json.dumps(S.parse_boxes(row["boxes"], strict=True))
                    except (ValueError, TypeError):
                        bad[0] += 1
                        continue
            cols = RUN_COLS if t == "run" else FRAME_COLS
            try:
                cur = c.execute("INSERT OR IGNORE INTO %s(%s) VALUES(%s)" % ("locate_run" if t == "run" else "locate_frame", ",".join(cols), ",".join("?" * len(cols))), [row.get(k) for k in cols])
            except Exception:                                                # noqa: BLE001  a malformed row is counted, never fatal
                bad[0] += 1
                continue
            if cur.rowcount == 1:
                ap[0] += 1
                touched.add((jid, rel))
    db.tx(go)
    return ap[0], bad[0], touched


class Puller(threading.Thread):
    """Pulls what the other Mac authored (and, once after a wipe, what it holds of OUR rows).  `call(base, path, params)` is dual._call in production (signed in a group, bearer for the hand-made pair)."""

    def __init__(self, peers_fn, call=None, clock=time.time, on_applied=None):
        super().__init__(daemon=True, name="dit-locate-sync")
        self.peers_fn, self.clock, self.on_applied = peers_fn, clock, on_applied
        if call is None:
            from . import dual
            call = lambda base, path, params: dual._call(base, path, params, timeout=15)[:2]       # noqa: E731
        self.call = call
        self.stop_ev = threading.Event()
        self.no_route = {}
        self.stats = {"applied": 0, "refused": 0, "resets": 0, "last": None}

    # ---- cursors
    @staticmethod
    def _cur(peer, author):
        return db.one("SELECT * FROM locate_sync_cur WHERE peer_uuid=? AND author=?", (peer, author))

    @staticmethod
    def _set_cur(peer, author, db_id, after):
        db.run("INSERT INTO locate_sync_cur(peer_uuid,author,db_id,after) VALUES(?,?,?,?) ON CONFLICT(peer_uuid,author) DO UPDATE SET db_id=excluded.db_id, after=excluded.after", (peer, author, db_id, int(after)))

    def _fetch(self, base, peer, author_key, params_author):
        """Pages until `more` is false (or 50 pages).  A changed peer db_id resets the cursor to 0 and starts over.  -> (items, last_next, peer_db_id, peer_slot) or None (peer without the route)."""
        cur = self._cur(peer, author_key)
        after = cur["after"] if cur else 0
        stored_dbid = cur["db_id"] if cur else None
        items, last, dbid, slot = [], after, stored_dbid, None
        for _ in range(50):
            params = {"after": after, "limit": PAGE}
            if params_author is not None:
                params["author"] = params_author
            st, r = self.call(base, "/api/locate/changes", params)
            if st == 404:
                return None
            if st != 200:
                raise RuntimeError("peer answered %s" % st)
            if stored_dbid is not None and r.get("db_id") != stored_dbid and not items:
                self.stats["resets"] += 1                                    # the peer was wiped or re-seeded: its numbers start again, so we do too
                after, stored_dbid = 0, r.get("db_id")
                self._set_cur(peer, author_key, r.get("db_id"), 0)
                continue
            dbid, slot = r.get("db_id"), r.get("slot")
            items += r.get("items") or []
            after = last = r.get("next", after)
            if not r.get("more"):
                break
        return items, last, dbid, slot

    def pull_peer(self, base, peer):
        """One round for one peer: its own rows (normal pull), then, when this Mac's lineage changed, the copy the peer holds of OUR rows.  Returns rows applied."""
        total = 0
        res = self._fetch(base, peer, -1, None)
        if res is None:
            self.no_route[peer] = self.clock() + NOROUTE_RETRY_S
            return 0
        items, last, dbid, slot = res
        if items:
            ap, bad, touched = apply_items(items, slot if slot is not None else items[0]["row"].get("slot"))
            total += ap
            self.stats["refused"] += bad
            self._after(touched)
        self._set_cur(peer, -1, dbid, last)
        # restore pass: only when this Mac has no record of having done it for its CURRENT lineage (a wiped Mac starts with none)
        mine = S.my_slot()
        mark = self._cur(peer, mine)
        if mark is None or mark["db_id"] != my_db_id():
            res = self._fetch(base, peer, mine, mine)
            if res is not None:
                items, last, _d, _s = res
                if items:
                    ap, bad, touched = apply_items(items, mine)
                    total += ap
                    self.stats["refused"] += bad
                    self._after(touched)
                self._set_cur(peer, mine, my_db_id(), last)
        self.stats["applied"] += total
        self.stats["last"] = self.clock()
        return total

    def _after(self, touched):
        for job_id, rel in touched:
            try:
                S.rebuild_tags(job_id, rel)                                  # the derived index of every clip the batch touched
                sh = S.shown_run(job_id, rel)
                if sh and sh[1]["complete"] and S.resumable_partial(job_id, rel) is None:
                    S.finish_clip_entries(job_id, rel, "")
            except Exception:                                                # noqa: BLE001
                log.exception("rebuild tags %s %s", job_id, rel)
        for jid in sorted({j for j, _r in touched if j is not None}):
            try:
                from . import locate_report
                locate_report.maybe_auto_refresh(jid)
            except Exception:                                                # noqa: BLE001
                log.debug("locate sync report refresh %s", jid, exc_info=True)
        if touched and self.on_applied:
            try:
                self.on_applied()                                            # a clip the peer just finished leaves our queue
            except Exception:                                                # noqa: BLE001
                log.exception("on_applied")

    def tick(self):
        n = 0
        for base, peer in self.peers_fn():
            if self.no_route.get(peer, 0) > self.clock():
                continue
            try:
                n += self.pull_peer(base, peer)
            except Exception as e:                                           # noqa: BLE001  a down peer is not an error
                log.debug("locate sync with %s: %s", base, e)
        return n

    def run(self):
        while not self.stop_ev.wait(EVERY_S):
            try:
                self.tick()
            except Exception:                                                # noqa: BLE001
                log.exception("locate sync tick")
