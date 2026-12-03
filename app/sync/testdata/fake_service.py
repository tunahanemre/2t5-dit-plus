"""A stand-in for the SYNC+ service, for the Go tests. Honors the scrubbed env, writes sync-plus.pid/.port/.token, serves /api/health, exits when DIT_PARENT_PID dies.
Mode is read from <DIT_STANDALONE_DIR>/fake-mode: "" (good) | "old" (no sync_only: an older server) | "badnonce" | "immortal" (ignores the parent) ."""
import json, os, secrets, socketserver, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

d = os.environ["DIT_STANDALONE_DIR"]
port = int(os.environ["DIT_PORT"])
ppid = int(os.environ.get("DIT_PARENT_PID", "0"))
try:
    mode = open(os.path.join(d, "fake-mode")).read().strip()
except OSError:
    mode = ""
with open(os.path.join(d, "fake-env.json"), "w") as f:
    json.dump(dict(os.environ), f)
nonce = secrets.token_hex(8)
token = secrets.token_hex(16)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/health":
            if mode == "old":
                return self._send(200, {"ok": True, "version": "0.2.0"})
            n = "deadbeef" if mode == "badnonce" else nonce
            return self._send(200, {"ok": True, "sync_only": True, "protocol": "syncplus-1", "nonce": n, "pid": os.getpid()})
        if self.path.startswith("/api/sp/"):
            if self.headers.get("X-DIT-Standalone") != token:
                return self._send(401, {"error": "token required"})
            if self.path.startswith("/api/sp/export/"):
                return self._send(200, {"state": "done", "files": [{"name": "x.xml", "path": "/tmp/syncplus-fake/x.xml"}]})
            return self._send(200, {"ok": True, "path": self.path})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if self.headers.get("X-DIT-Standalone") != token:
            return self._send(401, {"error": "token required"})
        with open(os.path.join(d, "fake-posts.log"), "a") as f:
            f.write(json.dumps({"path": self.path, "body": body.decode("utf-8", "replace")}) + "\n")
        self._send(200, {"ok": True, "batch": "b1"})


class Quick(HTTPServer):
    """Like the real service: no reverse DNS lookup on bind (HTTPServer.server_bind calls socket.getfqdn, 35 s on a hosted runner)."""
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), self.server_address[1]


srv = Quick(("127.0.0.1", port), H)
with open(os.path.join(d, "sync-plus.token"), "w") as f:
    f.write(token)
os.chmod(os.path.join(d, "sync-plus.token"), 0o600)
with open(os.path.join(d, "sync-plus.port"), "w") as f:
    f.write(str(port))
with open(os.path.join(d, "sync-plus.pid"), "w") as f:
    json.dump({"pid": os.getpid(), "ppid": ppid, "nonce": nonce, "port": port, "protocol": "syncplus-1", "started": time.time()}, f)


def watch():
    while mode != "immortal":
        time.sleep(0.2)
        try:
            os.kill(ppid, 0)
        except OSError:
            os._exit(0)


threading.Thread(target=watch, daemon=True).start()
srv.serve_forever()
