"""Gear = the 2T5 Assets item logic. Assets stays the owner; this is a read-through cache so the DIT works offline.

* refresh(): pull cameras / lenses / media / accessories from the Assets API (uid, code, category, group, brand, model,
  serial from the ids list, status, lend, specs) into the local `gear` table. No link -> the cache is used as it is.
* new gear typed on set is stored locally with a temporary id (L-xxxx), sync_state 'new', and pushed to Assets through its
  normal POST /api/assets when it can be reached; the local row is then replaced by the Assets uid/code.
* The per-project assignment (operator, camera, lenses, cards) lives in the DIT tables and refers to these uids.
"""
from __future__ import annotations
import json, logging, urllib.request, urllib.error, uuid
from . import db

log = logging.getLogger("dit.gear")
GROUPS = {"Cameras": "camera", "Lenses": "lens", "Media": "media", "Cards": "media"}


def assets_url():
    return str(db.get_setting("assets_url") or "").strip().rstrip("/")


def enabled():
    """True only when an asset-list link is set. A fresh install has none: nothing is fetched, nothing is sent."""
    return bool(assets_url())


def _get(path, timeout=8):
    with urllib.request.urlopen(assets_url() + path, timeout=timeout) as r:
        return json.loads(r.read().decode())


def _serial(item):
    for i in item.get("ids") or []:
        if "serial" in (i.get("kind") or "").lower():
            return i.get("value")
    return None


def upsert_items(items):
    n = 0
    for it in items:
        db.run("INSERT INTO gear(uid,code,category,grp,name,brand,model,serial,status,location,lend_json,specs_json,ids_json,assets_updated,origin,sync_state,fetched) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'assets','synced',?) ON CONFLICT(uid) DO UPDATE SET code=excluded.code,category=excluded.category,"
               "grp=excluded.grp,name=excluded.name,brand=excluded.brand,model=excluded.model,serial=excluded.serial,status=excluded.status,"
               "location=excluded.location,lend_json=excluded.lend_json,specs_json=excluded.specs_json,ids_json=excluded.ids_json,"
               "assets_updated=excluded.assets_updated,fetched=excluded.fetched",
               (it["uid"], it.get("code"), it.get("category"), it.get("group"), it.get("name"), it.get("brand") or "", it.get("model_name") or it.get("model") or "",
                _serial(it), it.get("effective_status") or it.get("status"), it.get("location"),
                json.dumps(it.get("lend") or it.get("borrowed") or None), json.dumps(it.get("specs") or []), json.dumps(it.get("ids") or []),
                it.get("updated_at"), db.now()))
        n += 1
    return n


def refresh():
    """Pull the filming gear. Returns {'ok':bool,'n':int,'error':...}; never raises. No gear source set = nothing to pull (no network call)."""
    if not enabled():
        return {"ok": False, "n": 0, "error": "no gear source set"}
    try:
        data = _get("/api/assets?category=Filming&limit=1000")
        items = data.get("items") if isinstance(data, dict) else data
        n = upsert_items(items or [])
        db.set_setting("gear_last_refresh", db.now())
        return {"ok": True, "n": n}
    except Exception as e:
        return {"ok": False, "error": type(e).__name__}


def push_new():
    """Send locally-created gear to Assets (normal POST /api/assets). Returns number pushed."""
    pushed = 0
    if not enabled():
        return 0
    for g in db.q("SELECT * FROM gear WHERE sync_state='new'"):
        body = {"name": g["name"], "category": g["category"] or "Filming", "group": g["grp"] or "", "brand": g["brand"] or "", "model_name": g["model"] or "",
                "note": "added on set by 2T5 DIT+" + ((" · serial " + g["serial"]) if g["serial"] else "")}
        try:
            req = urllib.request.Request(assets_url() + "/api/assets", data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Origin": assets_url()})
            with urllib.request.urlopen(req, timeout=10) as r:
                res = json.loads(r.read().decode())
            a = res.get("asset") or res
            if a.get("uid"):
                old = g["uid"]
                db.run("UPDATE gear SET uid=?, code=?, sync_state='synced', sync_note=NULL, origin='assets' WHERE uid=?", (a["uid"], a.get("code"), old))
                db.run("UPDATE camera SET gear_uid=? WHERE gear_uid=?", (a["uid"], old))
                db.run("UPDATE card SET gear_uid=? WHERE gear_uid=?", (a["uid"], old))
                db.run("UPDATE camera_lens SET gear_uid=? WHERE gear_uid=?", (a["uid"], old))
                pushed += 1
        except Exception as e:
            db.run("UPDATE gear SET sync_note=? WHERE uid=?", ("not sent yet: " + type(e).__name__, g["uid"]))
    return pushed


def add_local(name, group, brand="", model="", serial=""):
    uid = "L-" + uuid.uuid4().hex[:8]
    db.run("INSERT INTO gear(uid,category,grp,name,brand,model,serial,status,origin,sync_state,fetched) VALUES(?,?,?,?,?,?,?,?, 'set','new',?)",
           (uid, "Filming", group, name, brand, model, serial or None, "NEEDS-CONFIRMATION", db.now()))
    return uid


def list_gear(group=None):
    if group:
        return db.q("SELECT * FROM gear WHERE grp=? ORDER BY name", (group,))
    return db.q("SELECT * FROM gear WHERE grp IN ('Cameras','Lenses','Media','Cards') OR origin='set' ORDER BY grp,name")
