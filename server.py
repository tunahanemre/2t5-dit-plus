#!/usr/bin/env python3
"""2T5 DIT server. Binds 127.0.0.1:PORT (actions allowed) and, when the machine has one, its tailnet address (read-only unless
remote_actions is switched on). Never 0.0.0.0, never Funnel. There is NO delete route and no handler for DELETE/PUT/PATCH."""
from __future__ import annotations
import json, logging, mimetypes, os, re, socket, subprocess, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dit import config, db, chain, notify, api, projects, reports, gear, audit, ident, cameras, diskindex, volumes, guard, VERSION

PORT = int(os.environ.get("DIT_PORT", "2560"))
UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")
HUB = None
IDX = None
log = logging.getLogger("dit.http")


def tailnet_ip():
    """This machine's tailnet address: the 100.64.0.0/10 address on a local interface (no CLI, no GUI session needed),
    else the Tailscale CLI. None when the tailnet is down."""
    import ipaddress
    try:
        out = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=5).stdout
        for m in re.finditer(r"inet (\d+\.\d+\.\d+\.\d+)", out):
            a = ipaddress.ip_address(m.group(1))
            if a in ipaddress.ip_network("100.64.0.0/10"):
                return str(a)
    except Exception:
        pass
    for exe in ("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale"):
        if os.path.exists(exe):
            try:
                out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5).stdout.split()
                if out and out[0].startswith("100."):
                    return out[0]
            except Exception:
                pass
    return None


def route(method, pattern):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn)); return fn
    return deco


ROUTES = []
J = lambda **k: k


class Handler(BaseHTTPRequestHandler):
    server_version = "2T5-DIT/" + VERSION
    read_only = False

    def log_message(self, *a): pass

    def _send(self, code, body, ctype="application/json", extra=()):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'")
        for k, v in extra: self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000: raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode() or "{}")

    def _dispatch(self, method):
        u = urllib.parse.urlparse(self.path)
        path, qs = u.path, {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if method == "GET" and not path.startswith("/api/"):
            return self._static(path)
        if method not in ("GET", "POST"):
            return self._send(405, {"error": "no such method: this server has no delete, replace or edit route"}, extra=[("Allow", "GET, POST")])
        if method == "POST":
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"):
                return self._send(403, {"error": "cross-origin request refused"})
            if self.read_only and not db.get_setting("remote_actions", False):
                return self._send(403, {"error": "this address is read-only; act from the MacBook itself (or switch 'remote actions' on there)"})
        for m, rx, fn in ROUTES:
            if m == method:
                mt = rx.match(path)
                if mt:
                    try:
                        body = self._body() if method == "POST" else {}
                        res = fn(*mt.groups(), q=qs, body=body, h=self)
                        if isinstance(res, tuple): return self._send(*res)
                        return self._send(200, res)
                    except projects.Refused as e:
                        return self._send(400, {"error": str(e)})
                    except (ValueError, KeyError) as e:
                        return self._send(400, {"error": str(e)})
                    except Exception as e:
                        log.exception("route %s", path)
                        return self._send(500, {"error": "server error: %s" % type(e).__name__})
        self._send(404, {"error": "not found"})

    def _static(self, path):
        if path in ("/", ""): path = "/index.html"
        p = os.path.normpath(os.path.join(UI, path.lstrip("/")))
        if not p.startswith(UI) or not os.path.isfile(p):
            return self._send(404, {"error": "not found"})
        ct = mimetypes.guess_type(p)[0] or "application/octet-stream"
        self._send(200, open(p, "rb").read(), ct)

    def do_GET(self): self._dispatch("GET")
    def do_POST(self): self._dispatch("POST")
    def do_DELETE(self): self._dispatch("DELETE")
    def do_PUT(self): self._dispatch("PUT")
    def do_PATCH(self): self._dispatch("PATCH")


class RO(Handler):
    read_only = True


# ---------------- read routes ------------------------------------------------
@route("GET", "/api/health")
def _health(q, body, h): return {"ok": True, "version": VERSION, "now": db.now(), "watcher": HUB.watcher.is_alive(), "ascmhl": __import__("dit.mhl", fromlist=["x"]).available(), "volumes": len(HUB.vols), "running": list(HUB.running)}

@route("GET", "/api/state")
def _state(q, body, h): return {**api.state(HUB), "read_only": bool(h.read_only and not db.get_setting("remote_actions", False))}

@route("GET", "/api/projects")
def _projects(q, body, h): return {"projects": db.q("SELECT * FROM project ORDER BY name DESC"), "active": db.get_setting("active_project_id")}

@route("GET", "/api/project/(\\d+)")
def _project(pid, q, body, h): return api.project_detail(int(pid))

@route("GET", "/api/job/(\\d+)")
def _job(jid, q, body, h):
    j = db.one("SELECT * FROM job WHERE id=?", (int(jid),))
    if not j: return 404, {"error": "no such job"}
    return {"job": api.job_card(HUB, j), "files": db.q("SELECT f.rel,f.size,f.src_hash,(SELECT GROUP_CONCAT(role||':'||state) FROM job_file_dest d WHERE d.job_id=f.job_id AND d.rel=f.rel) copies FROM job_file f WHERE f.job_id=? ORDER BY f.rel LIMIT 5000", (int(jid),)),
            "events": db.q("SELECT ts,kind,text FROM event WHERE job_id=? ORDER BY id", (int(jid),))}

@route("GET", "/api/library")
def _library(q, body, h): return {"clips": api.library(q.get("q"))}

@route("GET", "/api/thumb/(\\d+)/(.+)")
def _thumb(jid, rel, q, body, h):
    c = db.one("SELECT thumb FROM clip WHERE job_id=? AND rel=?", (int(jid), urllib.parse.unquote(rel)))
    if not c or not c["thumb"] or not os.path.isfile(c["thumb"]): return 404, {"error": "no thumbnail"}
    return 200, open(c["thumb"], "rb").read(), "image/jpeg"

@route("GET", "/api/reports")
def _reports(q, body, h):
    return {"reports": db.q("SELECT id,level,ref,rev,fmt,sha256,created,project_id FROM report ORDER BY id DESC LIMIT 300")}

@route("GET", "/api/report/(\\d+)")
def _report(rid, q, body, h):
    r = db.one("SELECT * FROM report WHERE id=?", (int(rid),))
    if not r or not os.path.isfile(r["path"]): return 404, {"error": "no such report"}
    ct = {"html": "text/html; charset=utf-8", "pdf": "application/pdf", "csv": "text/csv", "json": "application/json"}[r["fmt"]]
    return 200, open(r["path"], "rb").read(), ct, [("Content-Disposition", 'inline; filename="%s"' % os.path.basename(r["path"]))]

@route("GET", "/api/gear")
def _gear(q, body, h): return {"gear": gear.list_gear(q.get("group")), "last_refresh": db.get_setting("gear_last_refresh"), "assets_url": gear.assets_url(), "pending": db.one("SELECT COUNT(*) n FROM gear WHERE sync_state='new'")["n"]}

@route("GET", "/api/alerts")
def _alerts(q, body, h): return {"alerts": db.q("SELECT * FROM alert ORDER BY id DESC LIMIT 200"), "telegram": notify.status()}

@route("GET", "/api/audit")
def _audit(q, body, h): return {"chain": audit.verify_chain(), "tail": audit.tail(int(q.get("n", 100)))}

@route("GET", "/api/camera-catalogue")
def _catalogue(q, body, h): return cameras.listing()

@route("GET", "/api/camera-rules")
def _rules(q, body, h): return {"rules": ident.FORMAT_RULES}

@route("GET", "/api/index/drives")
def _ixd(q, body, h): return {"drives": IDX.drives()}

@route("GET", "/api/index/browse")
def _ixb(q, body, h): return IDX.browse(q["drive"], q.get("path", ""))

@route("GET", "/api/index/search")
def _ixs(q, body, h): return {"results": IDX.search(q.get("q", ""))}

@route("GET", "/api/index/snapshots")
def _ixh(q, body, h): return {"snapshots": IDX.snapshots(q["drive"])}


# ---------------- action routes (loopback, or tailnet when switched on) ------------
@route("POST", "/api/project")
def _pc(q, body, h):
    pid = projects.create_project(body.get("name"), body.get("client", ""), body.get("descr", ""), body.get("daily_gb", 200))
    if body.get("activate", True): projects.set_active(pid)
    HUB.reconcile_jobs(); return {"id": pid}

@route("POST", "/api/project/active")
def _pa(q, body, h): projects.set_active(int(body["id"])); HUB.reconcile_jobs(); return {"ok": True}

@route("POST", "/api/day")
def _day(q, body, h): return {"id": projects.add_day(int(body["project_id"]), body.get("date"), body.get("label", ""))}

@route("POST", "/api/day/close")
def _dayclose(q, body, h):
    did = int(body["id"]); d = db.one("SELECT * FROM shoot_day WHERE id=?", (did,))
    db.run("UPDATE shoot_day SET status='closed', closed=? WHERE id=?", (db.now(), did))
    reports.build_day_reports(did); folders = reports.handover(did)
    jobs = db.q("SELECT state,total_bytes FROM job WHERE day_id=?", (did,))
    notify.alert("day_summary", "Day D%02d closed: %d card(s), %.1f GB. %s Day report and Resolve handover folder written." % (d["n"], len(jobs), sum(j["total_bytes"] for j in jobs) / 1e9,
                 "All cards safe." if all(j["state"] == "done" for j in jobs) else "Cards outstanding: %d." % sum(1 for j in jobs if j["state"] != "done")),
                 card_key="end of day", level="ok", dedupe="day:%d" % did, project_id=d["project_id"])
    return {"ok": True, "handover": folders}

@route("POST", "/api/camera")
def _cam(q, body, h):
    return {"id": projects.add_camera(int(body["project_id"]), body["label"], body.get("brand", ""), body.get("model", ""), body.get("body_serial", ""), body.get("gear_uid"), body.get("operator", ""),
                                        body.get("formats", ""), body.get("colour", ""), body.get("body_match_ok", False), body.get("lenses", []), body.get("model_id") or None, bool(body.get("rented")))}

@route("POST", "/api/card")
def _card(q, body, h):
    return {"id": projects.add_card(int(body["project_id"]), body.get("camera_id"), body["card_label"], body.get("operator", ""), body.get("serial", ""), body.get("volume_uuid", ""), body.get("volume_name", ""),
                                     body.get("brand", ""), body.get("model", ""), body.get("capacity"), body.get("gear_uid"))}

@route("POST", "/api/drive/prepare")
def _dp(q, body, h): HUB.prepare_drive(body["mount"]); return {"ok": True}

@route("POST", "/api/drive/assign")
def _da(q, body, h): projects.assign_drive(int(body["drive_id"]), int(body["project_id"]), body["role"], bool(body.get("force"))); HUB.reconcile_jobs(); return {"ok": True}

@route("POST", "/api/volume/mark-card")
def _mc(q, body, h): HUB.mark_card(body["mount"]); return {"ok": True}

@route("POST", "/api/job/(\\d+)/retry")
def _retry(jid, q, body, h): HUB.retry(int(jid)); return {"ok": True}

@route("POST", "/api/job/(\\d+)/pause")
def _pause(jid, q, body, h): HUB.pause(int(jid)); return {"ok": True}

@route("POST", "/api/job/(\\d+)/resume")
def _resume(jid, q, body, h):
    db.run("UPDATE job SET state='queued', reason=NULL WHERE id=? AND state='paused'", (int(jid),)); HUB.schedule(int(jid)); return {"ok": True}

@route("POST", "/api/job/(\\d+)/resolve")
def _resolve(jid, q, body, h):
    j = HUB.resolve_identity(int(jid), int(body["camera_id"]), body.get("card_label"), body.get("operator"), bool(body.get("write_id_file")))
    return {"ok": True, "job": j["id"], "identity": j["identity"]}

@route("POST", "/api/reverify")
def _rv(q, body, h):
    ids = body.get("job_ids") or [j["id"] for j in db.q("SELECT id FROM job WHERE day_id=?", (int(body["day_id"]),))] if body.get("day_id") else body.get("job_ids")
    return HUB.reverify([int(i) for i in ids], True)

@route("POST", "/api/index/reindex")
def _rx(q, body, h):
    busy = lambda mount: any((db.one("SELECT 1 FROM job_dest WHERE job_id=? AND root=?", (jid, mount))) for jid in HUB.running)
    return IDX.reindex(body["drive"], busy)

@route("POST", "/api/report/build")
def _rb(q, body, h):
    lvl = body["level"]
    if lvl == "card": reports.build_job_reports(int(body["id"]))
    elif lvl == "day": reports.build_day_reports(int(body["id"]))
    elif lvl == "project": reports.build_project_report(int(body["id"]))
    elif lvl == "clip": reports.build_clip_report(int(body["job_id"]), body["rel"])
    return {"ok": True}

@route("POST", "/api/gear/refresh")
def _gr(q, body, h): return gear.refresh()

@route("POST", "/api/gear/add")
def _ga(q, body, h): return {"uid": gear.add_local(body["name"], body.get("group", "Cameras"), body.get("brand", ""), body.get("model", ""), body.get("serial", ""))}

@route("POST", "/api/gear/import")
def _gi(q, body, h):
    if h.read_only: return 403, {"error": "loopback only"}
    return {"n": gear.upsert_items(body.get("items", []))}

@route("POST", "/api/settings")
def _set(q, body, h):
    for k, v in body.items():
        if k in config.DEFAULTS:
            db.set_setting(k, v); audit.log("setting", key=k, value=v)
    return {"ok": True}

@route("POST", "/api/alert/(\\d+)/dismiss")
def _ad(aid, q, body, h): db.run("UPDATE alert SET active=0 WHERE id=?", (int(aid),)); return {"ok": True}


def serve(host, port, handler):
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True, name="http-%s" % host).start()
    log.info("listening on %s:%d (%s)", host, port, "read-only" if handler.read_only else "actions")
    return srv


def main():
    global HUB, IDX
    from logging.handlers import RotatingFileHandler
    config.ensure_dirs()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s",
                        handlers=[RotatingFileHandler(config.path("logs", "server.log"), maxBytes=5_000_000, backupCount=3), logging.StreamHandler()])
    HUB = chain.Hub()
    HUB.start()
    IDX = diskindex.DiskIndex()
    HUB.indexer = IDX
    orig = HUB._attach
    def attach_and_index(mount):
        orig(mount)
        v = HUB.vols.get(mount)
        if v and v.get("kind") in ("card", "drive"):
            key = IDX.see(v, v["kind"])
            busy = lambda m: any(db.one("SELECT 1 FROM job_dest WHERE job_id=? AND root=?", (jid, m)) for jid in HUB.running)
            threading.Timer(15.0, lambda: IDX.reindex(key, busy)).start()
    HUB._attach = attach_and_index
    orig_d = HUB._detach
    HUB._detach = lambda m: (IDX.gone(m), orig_d(m))
    serve("127.0.0.1", PORT, Handler)
    bound = None
    while True:
        ip = tailnet_ip()
        if ip and ip != bound:
            try:
                serve(ip, PORT, RO); bound = ip
            except OSError as e:
                log.warning("tailnet bind %s failed: %s", ip, e)
        time.sleep(30)


if __name__ == "__main__":
    main()
