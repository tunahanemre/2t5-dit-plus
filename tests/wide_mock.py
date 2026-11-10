"""Mock data for the wide-layout page scripts (ui_wide.py, wide_shots.py): camera cards, drive cards and two collections on top of the real server.
"""
import json


def card(i, state):
    cp = [{"role": "A", "state": "complete", "drive": "BACKUP-A", "verified_files": 120, "mhl_ok": 1}, {"role": "B", "state": "complete" if state == "done" else "missing", "drive": "BACKUP-B", "verified_files": 120, "mhl_ok": 1, "reason": "Drive B is not plugged in"}]
    return {"key": "c:W%d" % i, "type": "card", "name": "CARD_W%d" % i, "camera": "Cam %s" % "AB"[i % 2], "card_label": "A00%d" % i, "roll": "A00%d" % i, "operator": "Alex", "family": "ARRI", "job_id": 900 + i,
            "state": state, "label": "Verified" if state == "done" else "One copy only", "safe": state == "done", "mount": "/Volumes/CARD_W%d" % i, "files": 120, "bytes": 52000000000, "copies": cp,
            "reason": "Copy B is missing.", "identity": "resolved", "alerts": [], "evidence": [], "decision": None}


def drive(i, role):
    return {"key": "d:W%d" % i, "type": "drive", "name": "BACKUP-%s" % role, "drive_id": "drv-w%d" % i, "state": "Assigned", "attached": True, "role": role, "capacity": 4000000000000, "free": 2500000000000,
            "mount": "/Volumes/BACKUP-%s" % role, "serial": "W%d" % i, "uuid": "UUID-W%d" % i, "used_by": [], "other_projects": []}


def mock(pg):
    link = {"state": "connected", "tone": "ok", "text": "Linked. Up to date.", "peer": "Mac mini", "role": "node"}
    pg.route("**/api/repl/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(link)))
    pg.route("**/api/node/link", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(link)))
    pg.route("**/api/node/macs", lambda r: r.fulfill(status=200, content_type="application/json", body='{"macs": []}'))
    cols = [{"id": 1, "name": "Report: Card A001 with a long name that must wrap and never be cut off", "kind": "report", "count": 5}, {"id": 2, "name": "Scene 12A", "kind": "smart", "count": 3}]
    pg.route("**/api/collections", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(cols)) if r.request.method == "GET" else r.continue_())

    def state(route):
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"}); j = r.json()
        j["cards"] = [c for c in j.get("cards", []) if c.get("type") not in ("card", "drive")] + [card(1, "done"), card(2, "one_copy"), card(3, "done"), drive(1, "A"), drive(2, "B")]
        route.fulfill(json=j)
    pg.route("**/api/state", state)

