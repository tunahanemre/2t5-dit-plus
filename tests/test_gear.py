import json, threading, http.server
from conftest import new_project
from dit import db, gear, projects

ITEMS = [{"uid": "A-0037", "code": "FLM-01-010", "category": "Filming", "group": "Cameras", "name": "Sony FX6", "brand": "Sony", "model_name": "ILME-FX6", "status": "CONFIRMED", "effective_status": "CONFIRMED",
          "location": "Istanbul", "ids": [{"kind": "Serial number", "value": "4201234"}], "specs": [{"label": "Colour", "value": "S-Log3"}], "updated_at": "2026-10-19T15:06:48Z"},
         {"uid": "A-0201", "code": "FLM-02-004", "category": "Filming", "group": "Lenses", "name": "FE 24-70 GM", "brand": "Sony", "status": "CONFIRMED", "ids": [], "specs": []}]


def fake_assets(online=True):
    posted = []
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(s):
            s.send_response(200); s.send_header("Content-Type", "application/json"); s.end_headers(); s.wfile.write(json.dumps({"items": ITEMS}).encode())
        def do_POST(s):
            body = json.loads(s.rfile.read(int(s.headers["Content-Length"])).decode()); posted.append(body)
            s.send_response(200); s.send_header("Content-Type", "application/json"); s.end_headers()
            s.wfile.write(json.dumps({"asset": {"uid": "A-0999", "code": "FLM-01-099", **body}}).encode())
        def log_message(s, *a): pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, posted


def test_assets_cache_offline_and_write_back(w):
    new_project(w)
    srv, posted = fake_assets()
    db.set_setting("assets_url", "http://127.0.0.1:%d" % srv.server_address[1])
    r = gear.refresh(); assert r["ok"] and r["n"] == 2
    g = db.one("SELECT * FROM gear WHERE uid='A-0037'")
    assert g["code"] == "FLM-01-010" and g["serial"] == "4201234" and g["grp"] == "Cameras"      # Assets item logic: uid, code, category/group, brand/model, serial, status
    srv.shutdown()
    assert gear.refresh()["ok"] is False and db.one("SELECT COUNT(*) n FROM gear")["n"] == 2        # offline: the cached copy stays
    uid = gear.add_local("Sony FX3", "Cameras", "Sony", "ILME-FX3", "SN-9")                          # new gear added on set, no link
    cid = projects.add_camera(w.pid, "Cam C", gear_uid=uid, operator="Can")
    assert db.one("SELECT sync_state FROM gear WHERE uid=?", (uid,))["sync_state"] == "new"
    assert gear.push_new() == 0 and "not sent" in db.one("SELECT sync_note FROM gear WHERE uid=?", (uid,))["sync_note"]
    srv2, posted = fake_assets(); db.set_setting("assets_url", "http://127.0.0.1:%d" % srv2.server_address[1])
    assert gear.push_new() == 1 and posted[0]["name"] == "Sony FX3"                                   # the normal POST /api/assets
    assert db.one("SELECT gear_uid FROM camera WHERE id=?", (cid,))["gear_uid"] == "A-0999"           # assignment follows the Assets id
    srv2.shutdown()
