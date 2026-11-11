"""API tests for manual folder creation & rename in the file browser (`/api/fs/mkdir`, `/api/fs/rename`, `/api/fs/mkdir-policy`).

Uses real sandbox disk images (`hdiutil` with `-nobrowse`, detached on teardown via `w.imgs.cleanup()`). Never touches live servers or real drives.
"""
from __future__ import annotations
import http.client
import json
import os
import threading
import time
import types
import pytest

from conftest import card, drive, new_project, plug
from helpers import free_port, wait_for
from dit import audit, choice, config, db, diskindex, fsbrowse
import server


def _http_Server(w, monkeypatch):
    """Spin up `server.Handler` (loopback) + `server.RO` (tailnet read-only simulation) on two free ports against `w.hub` and a fresh `DiskIndex`."""
    idx = diskindex.DiskIndex(os.path.join(config.DATA, "index", "index.db"))
    w.hub.indexer = idx
    monkeypatch.setattr(server, "HUB", w.hub)
    monkeypatch.setattr(server, "IDX", idx)
    monkeypatch.setattr(server, "READY", True)

    p_rw = free_port()
    p_ro = free_port()
    srv_rw = server.ThreadingHTTPServer(("127.0.0.1", p_rw), server.Handler)
    srv_ro = server.ThreadingHTTPServer(("127.0.0.1", p_ro), server.RO)
    t_rw = threading.Thread(target=srv_rw.serve_forever, daemon=True)
    t_ro = threading.Thread(target=srv_ro.serve_forever, daemon=True)
    t_rw.start()
    t_ro.start()
    return idx, p_rw, p_ro, srv_rw, srv_ro


def _post(port, path, body):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    raw = json.dumps(body).encode()
    c.request("POST", path, body=raw, headers={"Content-Type": "application/json"})
    r = c.getresponse()
    data = json.loads(r.read().decode() or "{}")
    c.close()
    return r.status, data


def _get(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    c.request("GET", path)
    r = c.getresponse()
    data = json.loads(r.read().decode() or "{}")
    c.close()
    return r.status, data


def test_mkdir_backup_allowed_indexed_audited_and_unplugged_refused(w, monkeypatch):
    new_project(w)
    idx, p_rw, p_ro, srv_rw, srv_ro = _http_Server(w, monkeypatch)
    try:
        mp = drive(w, "BACKUP-A", "A")
        v = w.hub.vols[mp]
        dkey = idx.see(v, "drive")
        assert idx.reindex(dkey, wait=True)["ok"]

        # Policy says Backup drive is writable without confirm
        st_pol, pol = _get(p_rw, "/api/fs/mkdir-policy")
        assert st_pol == 200 and pol["read_only"] is False
        assert pol["drives"][dkey] == {"ok": True, "confirm": None, "why": ""}

        # 1. Create folder at drive root via {path, name}
        code, res = _post(p_rw, "/api/fs/mkdir", {"path": mp, "name": "00-SELECTS"})
        assert code == 200 and res["ok"] is True
        assert res["folder"]["name"] == "00-SELECTS" and res["folder"]["path"] == "00-SELECTS"
        assert res["folder"]["user_created"] is True
        assert os.path.isdir(os.path.join(mp, "00-SELECTS"))

        # 2. Create nested folder via {drive, path, name}
        code2, res2 = _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "00-SELECTS", "name": "DAY01"})
        assert code2 == 200 and res2["folder"]["path"] == "00-SELECTS/DAY01"
        assert os.path.isdir(os.path.join(mp, "00-SELECTS", "DAY01"))

        # 3. Appears in saved index immediately AND survives reindex AND survives unplugging
        b_root = idx.browse(dkey, "")
        assert any(f["name"] == "00-SELECTS" and f.get("user_created") is True for f in b_root["folders"])
        b_sub = idx.browse(dkey, "00-SELECTS")
        assert [f["name"] for f in b_sub["folders"]] == ["DAY01"]

        assert idx.reindex(dkey, wait=True)["ok"]
        assert [f["name"] for f in idx.browse(dkey, "00-SELECTS")["folders"]] == ["DAY01"]

        # 4. Audit log records every folder created and keeps hash chain intact
        assert audit.verify_chain()["ok"] is True
        mkdir_events = [e for e in audit.tail(50) if e.get("a") == "fs_mkdir"]
        assert {e["path"] for e in mkdir_events} >= {"00-SELECTS", "00-SELECTS/DAY01"}

        # 5. Unplugging the drive keeps the folder in the saved index, but refuses new mkdir with "Plug the drive in to create folders"
        w.imgs.detach("BACKUP-A")
        idx.gone(mp)
        assert [f["name"] for f in idx.browse(dkey, "00-SELECTS")["folders"]] == ["DAY01"]

        _, pol_off = _get(p_rw, "/api/fs/mkdir-policy")
        assert pol_off["drives"][dkey]["ok"] is False
        assert "Plug the drive in to create folders" in pol_off["drives"][dkey]["why"]

        code_unp, res_unp = _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "00-SELECTS", "name": "OFFLINE"})
        assert code_unp == 409 and "Plug the drive in to create folders" in res_unp["error"]
        code_unp2, res_unp2 = _post(p_rw, "/api/fs/mkdir", {"path": mp, "name": "OFFLINE2"})
        assert code_unp2 == 409 and "Plug the drive in to create folders" in res_unp2["error"]
    finally:
        srv_rw.shutdown()
        srv_ro.shutdown()


def test_mkdir_refused_on_card_offlimits_boot_and_tailnet(w, monkeypatch):
    new_project(w)
    idx, p_rw, p_ro, srv_rw, srv_ro = _http_Server(w, monkeypatch)
    try:
        mp_bak = drive(w, "BACKUP-SAFE", "A")
        dkey_bak = idx.see(w.hub.vols[mp_bak], "drive")

        # --- A. Camera card (mounted Sony card source + Card-role drive) ---
        card(w, "CAMA_A099", clips=1, size_kb=64)
        mp_card = plug(w, "CAMA_A099")
        wait_for(lambda: mp_card in w.hub.vols, 20, what="card seen")
        dkey_card = idx.see(w.hub.vols[mp_card], "card")

        for payload in ({"path": mp_card, "name": "NEVER"}, {"drive": dkey_card, "path": "", "name": "NEVER"}):
            c_card, r_card = _post(p_rw, "/api/fs/mkdir", payload)
            assert c_card == 403 and "card" in r_card["error"].lower()
        assert not os.path.exists(os.path.join(mp_card, "NEVER"))

        # Even a plain blank volume whose user-chosen role in drive_choice is 'card' is refused
        w.imgs.make("CARD_ROLE", 64, "Journaled HFS+")
        mp_crole = w.imgs.attach("CARD_ROLE")
        wait_for(lambda: mp_crole in w.hub.vols or os.path.isdir(mp_crole), 10, what="blank card")
        from dit import volumes as volmod
        vp = volmod.probe(mp_crole)
        db.run(
            "INSERT OR REPLACE INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (choice.make_key(vp), "card", vp["name"], vp.get("hw_serial"), vp.get("volume_uuid"), vp.get("capacity") or 0, vp.get("fs"), None, "user", db.now(), db.now()),
        )
        dkey_crole = idx.see(vp, "drive")
        c_cr, r_cr = _post(p_rw, "/api/fs/mkdir", {"drive": dkey_crole, "path": "", "name": "NOPE"})
        assert c_cr == 403 and "card" in r_cr["error"].lower()
        assert not os.path.exists(os.path.join(mp_crole, "NOPE"))

        # --- B. Off-limits drive (A001 and explicit off_limits role) ---
        w.imgs.make("A001", 64, "Journaled HFS+")
        mp_off = w.imgs.attach("A001")
        c_off, r_off = _post(p_rw, "/api/fs/mkdir", {"path": mp_off, "name": "FORBIDDEN"})
        assert c_off == 403 and "off limits" in r_off["error"].lower()
        assert not os.path.exists(os.path.join(mp_off, "FORBIDDEN"))

        w.imgs.make("CLIENT-VAULT", 64, "Journaled HFS+")
        mp_vault = w.imgs.attach("CLIENT-VAULT")
        vv = volmod.probe(mp_vault)
        db.run(
            "INSERT OR REPLACE INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (choice.make_key(vv), "off_limits", vv["name"], vv.get("hw_serial"), vv.get("volume_uuid"), vv.get("capacity") or 0, vv.get("fs"), None, "user", db.now(), db.now()),
        )
        choice.refresh_registry()
        dkey_vault = idx.see(vv, "drive")
        c_v, r_v = _post(p_rw, "/api/fs/mkdir", {"drive": dkey_vault, "path": "", "name": "FORBIDDEN"})
        assert c_v == 403 and "off limits" in r_v["error"].lower()
        assert not os.path.exists(os.path.join(mp_vault, "FORBIDDEN"))

        # --- C. Boot disk & paths outside mounted drives ---
        for bad_path in ("/", "/tmp", w.root, "/Users"):
            c_b, r_b = _post(p_rw, "/api/fs/mkdir", {"path": bad_path, "name": "NEVER-ON-BOOT"})
            assert c_b == 403 and ("system disk" in r_b["error"].lower() or "plugged-in drive" in r_b["error"].lower())
        assert not os.path.exists(os.path.join(w.root, "NEVER-ON-BOOT"))

        # Path traversal is refused
        c_tr, _ = _post(p_rw, "/api/fs/mkdir", {"path": mp_bak + "/../escape", "name": "NOPE"})
        assert c_tr == 400
        c_tr2, _ = _post(p_rw, "/api/fs/mkdir", {"drive": dkey_bak, "path": "../escape", "name": "NOPE"})
        assert c_tr2 == 400

        # --- D. Read-only tailnet view (even if remote_actions=True!) ---
        db.set_setting("remote_actions", True)
        c_ro, r_ro = _post(p_ro, "/api/fs/mkdir", {"path": mp_bak, "name": "TAILNET-NO"})
        assert c_ro == 403
        # Direct route handler check with h.read_only=True as well
        c_ro2, r_ro2 = server._fs_mkdir({}, {"path": mp_bak, "name": "TAILNET-NO"}, types.SimpleNamespace(read_only=True))
        assert c_ro2 == 403 and r_ro2.get("read_only_view") is True
        _, pol_ro = _get(p_ro, "/api/fs/mkdir-policy")
        assert pol_ro["read_only"] is True and pol_ro["drives"][dkey_bak]["ok"] is False
        assert not os.path.exists(os.path.join(mp_bak, "TAILNET-NO"))
    finally:
        srv_rw.shutdown()
        srv_ro.shutdown()


def test_mkdir_ignore_drive_requires_in_page_confirm_then_allows(w, monkeypatch):
    new_project(w)
    idx, p_rw, _p_ro, srv_rw, srv_ro = _http_Server(w, monkeypatch)
    try:
        w.imgs.make("SHUTTLE-IGN", 64, "Journaled HFS+")
        mp_ign = w.imgs.attach("SHUTTLE-IGN")
        from dit import volumes as volmod
        vi = volmod.probe(mp_ign)
        db.run(
            "INSERT OR REPLACE INTO drive_choice(drive_key,role,name,serial,volume_uuid,size,fs,family,source,chosen_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (choice.make_key(vi), "ignore", vi["name"], vi.get("hw_serial"), vi.get("volume_uuid"), vi.get("capacity") or 0, vi.get("fs"), None, "user", db.now(), db.now()),
        )
        choice.refresh_registry()
        dkey_ign = idx.see(vi, "drive")

        _, pol = _get(p_rw, "/api/fs/mkdir-policy")
        assert pol["drives"][dkey_ign] == {"ok": True, "confirm": "ignore", "why": ""}

        # Step 1: Without confirm_ignore -> 400 with exact Ignore confirm text and "Create anyway"
        c1, r1 = _post(p_rw, "/api/fs/mkdir", {"drive": dkey_ign, "path": "", "name": "HANDOFF"})
        assert c1 == 400
        assert r1["error"] == "This drive is set to Ignore. Create the folder anyway?"
        assert r1["confirm"] == "confirm_ignore"
        assert r1["confirm_label"] == "Create anyway"
        assert not os.path.exists(os.path.join(mp_ign, "HANDOFF"))

        # Step 2: With confirm_ignore=True -> 200, created, indexed, and audited
        c2, r2 = _post(p_rw, "/api/fs/mkdir", {"drive": dkey_ign, "path": "", "name": "HANDOFF", "confirm_ignore": True})
        assert c2 == 200 and r2["ok"] is True
        assert os.path.isdir(os.path.join(mp_ign, "HANDOFF"))
        assert any(f["name"] == "HANDOFF" for f in idx.browse(dkey_ign, "")["folders"])
        ev = [e for e in audit.tail(10) if e.get("a") == "fs_mkdir" and e.get("path") == "HANDOFF"]
        assert ev and ev[-1]["ignore_confirmed"] is True
    finally:
        srv_rw.shutdown()
        srv_ro.shutdown()


def test_mkdir_illegal_names_show_fix_duplicates_offer_2_and_rename(w, monkeypatch):
    new_project(w)
    idx, p_rw, _p_ro, srv_rw, srv_ro = _http_Server(w, monkeypatch)
    try:
        # Test on a real ExFAT sandbox image so real exFAT kernel rules are exercised too
        mp = drive(w, "BAK_EXFAT", "A", mb=64, fs="ExFAT")
        dkey = idx.see(w.hub.vols[mp], "drive")

        illegal_samples = [
            "",
            "   ",
            ".",
            "..",
            ".hidden",
            "Day 1: Cam A",
            "A/B",
            "A\\B",
            "clip*01",
            "what?",
            'quote"name',
            "<angle>",
            "pipe|name",
            "trailing.",
            " leading",
            "trailing ",
            "bad\x07ctrl",
            "CON",
            "aux.v1",
            "LPT2",
            "X" * 280,
        ]
        for bad in illegal_samples:
            code, res = _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "", "name": bad})
            assert code == 400 and res.get("illegal") is True and res.get("fix"), (bad, code, res)
            # Every offered fix must itself be accepted cleanly on a real ExFAT volume
            c_ok, r_ok = _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "", "name": res["fix"]})
            assert c_ok == 200 and os.path.isdir(os.path.join(mp, r_ok["folder"]["name"])), (bad, res["fix"], c_ok, r_ok)

        # Duplicate check -> offers "SELECTS (2)", then "SELECTS (3)" (including case-insensitive match)
        assert _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "", "name": "SELECTS"})[0] == 200
        c_dup1, r_dup1 = _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "", "name": "SELECTS"})
        assert c_dup1 == 409 and r_dup1["exists"] is True and r_dup1["suggestion"] == "SELECTS (2)"

        c_dup_ci, r_dup_ci = _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "", "name": "selects"})
        assert c_dup_ci == 409 and r_dup_ci["suggestion"] == "selects (2)"

        assert _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "", "name": r_dup1["suggestion"]})[0] == 200
        c_dup2, r_dup2 = _post(p_rw, "/api/fs/mkdir", {"drive": dkey, "path": "", "name": "SELECTS"})
        assert c_dup2 == 409 and r_dup2["suggestion"] == "SELECTS (3)"

        # Rename: allowed on empty user-created folder; updates disk, saved index, and audit log
        c_rn, r_rn = _post(p_rw, "/api/fs/rename", {"drive": dkey, "path": "SELECTS (2)", "name": "SELECTS-B"})
        assert c_rn == 200 and r_rn["folder"]["name"] == "SELECTS-B"
        assert os.path.isdir(os.path.join(mp, "SELECTS-B")) and not os.path.exists(os.path.join(mp, "SELECTS (2)"))
        b_names = [f["name"] for f in idx.browse(dkey, "")["folders"]]
        assert "SELECTS-B" in b_names and "SELECTS (2)" not in b_names
        assert any(e.get("a") == "fs_rename" and e.get("path") == "SELECTS-B" for e in audit.tail(20))

        # Rename refused on a folder NOT created by the user
        os.makedirs(os.path.join(mp, "OFFLOADED-CAM-A"), exist_ok=True)
        c_non_user, r_non_user = _post(p_rw, "/api/fs/rename", {"drive": dkey, "path": "OFFLOADED-CAM-A", "name": "TAMPER"})
        assert c_non_user == 403 and os.path.isdir(os.path.join(mp, "OFFLOADED-CAM-A"))

        # Rename refused once a user-created folder contains files
        with open(os.path.join(mp, "SELECTS-B", "clip.mov"), "wb") as f:
            f.write(b"data")
        c_non_empty, _ = _post(p_rw, "/api/fs/rename", {"drive": dkey, "path": "SELECTS-B", "name": "SELECTS-C"})
        assert c_non_empty == 400 and os.path.isdir(os.path.join(mp, "SELECTS-B"))
    finally:
        srv_rw.shutdown()
        srv_ro.shutdown()
